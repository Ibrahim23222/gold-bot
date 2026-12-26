# Live Integration Readiness Review

Review scope: isolated development branch only. This document does not authorize merging, deployment, or changes to the running FadeHost bot.

## Current boundary

- The development-branch `bot.py` runs the fail-closed startup preflight and uses `MinuteCandleBuilder` plus `MarketGapGuard` in its live tick path. It does not start the admin database/payment system, trade ledger/outbox sender, VIP worker, report scheduler, backup jobs, or automatic backfill. The live FadeHost copy has not been changed.
- `market_data.py` preserves BiQuote's provider UTC source timestamp separately from local `received_at`; the provider timestamp, not process receive time, defines live candle boundaries.
- `market_feed_contract.py` validates symbol, finite positive bid/ask/mid, spread ordering, provider timestamp, and separate process receive time.
- `market_candles.py` is connected to the development bot's live tick path. `MarketGapGuard` pauses new-entry analysis on unresolved startup/reconnect gaps; active-trade monitoring continues on valid ticks.
- The owner-approved retention schedule is `docs/operations/DATA_RETENTION_AND_DELETION_POLICY.md` version 1.1 (2026-12-14). Approval sets policy durations only; no deletion scheduler, erasure workflow, or encrypted backup is active. Table/column mapping, unresolved trade/admin/configuration retention categories, legal-hold tests, and restore verification remain open.
- Existing Arabic signal and result templates must remain byte-for-byte unchanged.
- SMC/ICT are explicitly postponed to a separate future phase. A documentation-only preparation brief is isolated at `docs/future/SMC_ICT_PREPARATION.md`; it adds no runtime code, database fields, signal filters, or activation. Implementation remains blocked until the owner explicitly authorizes that phase.

## Confirmed integration blockers

### 1. Live provider-timestamp candle integration — development branch complete; external validation pending

The development-branch `bot.py` now consumes the provider UTC timestamp from normalized BiQuote ticks and delegates M1 construction to `MinuteCandleBuilder`. Local `received_at` remains diagnostic only and is never used as a substitute for a missing provider timestamp. Missing/empty provider timestamps are rejected.

Stale/out-of-order ticks are ignored before they can affect candle construction or trade monitoring. A startup history/live-feed gap or a later reconnect gap trips `MarketGapGuard`; new-entry analysis and signal publication remain paused, no synthetic candles are created, and valid ticks continue to reach the active-trade monitor.

The guard is intentionally not auto-cleared. Recovery requires a controlled restart after any active trade is resolved, loading 200 contiguous closed historical M1 candles, and verifying that the first live provider minute immediately follows the final historical minute.

Remaining external validation:
- Confirm actual BiQuote ReceiveTick payload timestamp semantics and session/market-closure behavior using real provider observations.
- Verify FadeHost reconnect, persistent storage, and controlled restart behavior without touching the live bot.
- Keep automatic backfill disabled until the historical/live source provenance and API response semantics are independently verified.
- Test the full feed lifecycle on a private test service; mocked parser tests are not provider/FadeHost end-to-end evidence.

### 2. Historical backfill and unresolved-gap recovery remain intentionally manual

`market_gap_guard.py` records a pending missing-minute interval and keeps its guard paused. The development bot does not auto-clear a gap and does not generate synthetic candles. The BiQuote history adapter can structurally validate candidate 1-minute bars, but it is not connected to an automatic live repair path.

Important limitation: structural validation cannot prove where a candle came from or that historical OHLC uses the same upstream source as the live tick stream. BiQuote's documented history may combine upstream sources and does not expose per-bar provenance. Therefore automatic backfill and automatic gap clearing remain disabled.

Before enabling any backfill:
- Verify the authoritative BiQuote historical endpoint contract, timezone semantics, completeness, rate limits, retention limits, and source provenance.
- Prove historical bars and live ticks represent the same instrument/feed and session boundaries.
- Merge only provider-returned genuine candles; reject duplicate, missing, out-of-order, overlapping, open, or malformed bars.
- Keep signal generation paused until the full gap is independently proven contiguous.
- Test reconnect, repeated disconnect, stale history, partial response, malformed response, overnight/session closures, and process restart while paused.

### 3. BiQuote historical backfill adapter is prepared but not live-integrated

Official BiQuote documentation describes GET /api/{symbol}/ohlc with interval=1m, from, to, and limit; it documents a rolling M1 window of up to 300 bars, not a long-term archive. The same docs describe GET /api/{symbol}/history for historical ticks (count 1–1000), but ticks are sampled rather than every upstream tick.

A new biquote_history.py adapter requests an exact UTC 1-minute range and accepts it only when every requested minute is returned as a closed candle with valid OHLC values. It sorts provider bars, rejects duplicates/open bars/missing minutes, and refuses gaps beyond the documented M1 rolling window. Tests use mocked HTTP responses only; no live endpoint response has been tested in this change.

Important provider caveat: BiQuote documents that OHLC history is sourced from Yahoo bootstrap, real-time tick aggregation, and MT5 historical feeds. The endpoint does not expose per-bar source provenance in the documented response. Confirm that this mixed provider history is acceptable for the bot's continuity contract before using it to repair a production gap.

Required before integration:
- Validate the current live ReceiveTick payload and its timestamp field against actual production messages; preserve the provider timestamp as source time.
- On reconnect, resubscribe and use provider source timestamps to determine the precise missing interval.
- Fetch the exact 1m OHLC interval only within the available rolling window; if the endpoint cannot return every minute, keep signal generation paused.
- Decide and document whether BiQuote's mixed-source OHLC history is acceptable for historical repair; do not claim per-bar source provenance.
- Insert only the validated real bars into candle history before clearing the pause; do not manufacture bars.
- Test actual HTTP status/429/503 behavior, stale/closed-market responses, response ordering, and reconnect timing before live activation.

### 2. Trade runtime operations span multiple database transactions

`trade_runtime.create_signal_record`, `enqueue_trade_update`, and `finalize_trade` now use one `BEGIN IMMEDIATE` transaction each. Trade row changes, immutable lifecycle events, and all VIP/public outbox rows commit or roll back together. A failure during the second channel enqueue cannot leave a partially recorded signal, update, or final result.

The Telegram network call itself remains outside SQLite (it cannot participate in a DB transaction). After Telegram returns a message ID, `trade_outbox.mark_sent` atomically records the notification acknowledgement and, for entry messages, the channel publication pointer. If a conflicting publication ID exists, both DB writes roll back and the notification remains in-flight for expiry to uncertain/manual review.

Automated crash-injection tests now verify rollback after the first channel outbox insert for entry, update, and final-result paths; retrying the same operation then repairs cleanly without duplicate trades/events or message-template changes. Separate tests verify atomic acknowledgement/publication persistence and conflict rollback.

Remaining before live integration:
- Add autonomous startup reconciliation for committed ledger/outbox rows and interrupted jobs. A read-only delivery-integrity inspector now reports missing creation/final notifications, uncertain sends, in-flight sends, and publication-pointer mismatches; it never repairs message content or resends. Operator UI and alert routing remain required.
- Expand process-kill/restart tests around the network send boundary, including Telegram acceptance followed by lost response and the manual owner reconciliation path.
- Ensure final-result delivery remains queued independently for VIP and public, including public results for VIP-only entries.

### 3. Telegram delivery has an unavoidable ambiguous-send window

The outbox moves expired in-flight sends to `uncertain` rather than automatically retrying them. A future worker must distinguish definite Telegram rejection from an ambiguous timeout/disconnect after Telegram may have accepted the message.

Required before live integration:
- Only mark an item retryable when failure is known to be pre-acceptance/definite.
- Mark ambiguous outcomes `uncertain`; never auto-resend them.
- Backend functions now support owner-only, audited reconciliation of uncertain rows: confirm sent with the Telegram message ID, or explicitly authorize retry using a deliberate confirmation phrase after checking the channel.
- The retry path remains manual; it must never be invoked automatically. A Telegram/admin UI for these owner actions and end-to-end operator tests are still required.
- Entry delivery acknowledgement and its publication pointer now commit in one SQLite transaction. The maintenance cycle also runs a read-only delivery-integrity inspection after safe publication-link reconciliation. Missing final message text is never invented; uncertain sends are never auto-resubmitted.

### 4. Existing live trade state is not yet reconciled with the new ledger

The current bot stores its active trade and channel message IDs in `/data/gold_ai_state.json`. The new SQLite ledger is separate.

The read-only legacy validator now checks:
- exact top-level state contract and required active-trade fields;
- finite positive prices, entry-zone and directional stop/target ordering;
- current protective stop against the saved protection stage;
- consistency between `next_target` and `protection_stage`;
- timezone-aware last-signal candle, Telegram message IDs, and public quota/date consistency.

A separate `state_reconciliation.py` compares a validated legacy preview with caller-supplied ledger snapshots. It detects missing/multiple open trades, static trade mismatches, and runtime-state mismatches. It is read-only and always returns `migration_allowed: false`; even a complete match is preview-only and requires human approval.

Important limitation found in the original live `bot.py`: if `active_trade` is a dictionary but lacks required fields, `load_state()` logs an error and continues without restoring the trade. It may then run as if no trade is active. The importer prevents accepting such a state. The development branch's `bot.py` now calls `startup_guard.py` before proceeding: missing state blocks by default, malformed/incomplete/unknown fields block, and a fresh install requires the explicit `GOLD_AI_ALLOW_EMPTY_STATE=1` environment flag. This change is confined to the PR branch and has not been deployed to FadeHost.

Required before integration:
- Obtain a sanitized copy of the actual FadeHost state JSON and run the validator against it; synthetic unit tests do not establish compatibility with the production file.
- Validate the branch startup guard against a sanitized real FadeHost state file and confirm the actual persistent path and first-run policy before deployment. No production state file has yet been tested.
- Reconcile the JSON trade with SQLite trade, protection stage, candle identity, channel message IDs, and last-signal marker.
- Prove restart recovery and duplicate-signal prevention before switching the source of truth.
- Keep a tested rollback path to the existing state file.

### 5. No production activation gate is complete

The current CI validates isolated modules, not Telegram-to-TRON-to-subscription end-to-end behavior or live trading lifecycle behavior.

Required before deployment:
- End-to-end tests with mocked Telegram, mocked TRON provider, temporary SQLite, and simulated process crashes.
- Encrypted off-host backups and a tested restore drill; current SQLite backups are plaintext.
- Secrets and permissions review, dependency pinning, monitoring/alerting, and operator runbooks.
- Separate explicit approval for merge and for FadeHost deployment.

## Acceptance gate

Do not merge or deploy until every blocker above has an implementation, automated tests, reviewed recovery behavior, and a documented owner-approved operational procedure. No item in this review changes the live bot or its message templates.


### 6. State persistence failure handling is partially integrated in the development branch

The branch now includes:
- `state_persistence.py`: same-directory temporary JSON write, UTF-8 serialization, rejection of non-finite values, file flush/fsync, atomic replace, and parent-directory fsync. Failures raise `PersistenceError`.
- `TradingPersistenceGuard`: one-way in-process latch. Once tripped, guarded trade/signal functions reject further work.
- `bot.py`: `save_state()` no longer swallows persistence errors. A failure trips the guard and propagates; the market monitor stops rather than reconnecting and continuing. Shutdown skips a second save after a latched failure.
- A best-effort persistent marker at `/data/gold_ai_state.json.persistence_failed`. If it was durably written, the next startup blocks until an owner has reconciled the state and explicitly removes the marker. The bot never clears it automatically.
- Unit tests cover atomic replacement, fsync/replace failure, marker persistence/startup blocking, and the one-way latch.
- Bot-level tests import the development bot with Telegram stubs and verify failed daily-quota reset, entry-state persistence after both channels accepted the signal, TP1/TP2 protection-state persistence, stop-loss close persistence, final TP3 close persistence, shutdown persistence failure, startup marker enforcement, blocked price/trade/signal processing, no market-feed respawn after a latch, and shutdown save suppression after a known failure. Telegram sends are mocked; no real channel or FadeHost calls occur.

**Critical limitation:** marker creation itself can fail when the volume is unavailable or read-only. In that case a host-level automatic restart could load the previous state and cannot be proven safe by this process-local latch. The marker is a defense-in-depth mechanism, not a substitute for an external operator-controlled restart gate or durable transactional ledger/outbox.

**Telegram ambiguity remains unresolved in the legacy bot path:** entry/result messages can be accepted by Telegram before the corresponding JSON state write fails. Such a send may be uncertain, and a restart from the previous state could duplicate a notification or replay a lifecycle transition. The new SQLite outbox supports safer acknowledgement/reconciliation, but it is not wired into the live `bot.py` path. Do not auto-resend or infer delivery from a failed client call.

Required before any deployment:
- Add process-kill/restart and Telegram accepted-then-client-error simulations; current tests cover successful mocked channel acceptance followed by a failed state write, but not a lost Telegram response.
- Establish a host-level restart gate that cannot restart trading after a persistence failure until owner reconciliation, including the case where the marker cannot be written.
- Test file and directory fsync semantics on the actual FadeHost persistent volume.
- Obtain and validate a sanitized copy of the real `/data/gold_ai_state.json`; synthetic fixtures do not establish production schema compatibility.
- Move lifecycle notifications to the durable outbox with owner reconciliation for ambiguous sends before considering production integration.

Until these gates pass, this is development-branch hardening only. Do not merge, deploy to FadeHost, or connect the new ledger/outbox to the running bot.

### 7. Ambiguous Telegram sends now stop the legacy bot path in-process

The development-branch bot.py now treats any exception raised by a Telegram send during entry publication or trade-result delivery as an uncertain outcome. It trips the one-way persistence guard, attempts to write the existing failure marker, raises PersistenceError, and does not continue to the next channel or advance the lifecycle in that process. This is deliberately conservative: a timeout or dropped response can occur after Telegram accepted the request. The Arabic message templates are unchanged.

New mocked regression tests simulate Telegram accepting a request and then the client raising a timeout/connection error. They verify that only one channel send is attempted, trade state is not advanced, the in-process guard trips, and the failure marker is written when storage is available. These tests do not contact Telegram.

Important remaining limitation: this does not provide a durable cross-system transaction and cannot guarantee safety if the marker cannot be written and the host restarts the process automatically. The legacy bot still does not use the SQLite outbox. An exception that is actually a definite Telegram rejection is also conservatively treated as uncertain pending owner inspection.

### 8. Process-kill testing of atomic JSON replacement

New subprocess tests terminate a real child process at two controlled points: after the temporary file has been flushed/fsynced but before os.replace, and after os.replace but before parent-directory fsync. The first case verifies the previous JSON remains intact; the second verifies the replacement is a complete parseable JSON document. These are process-kill tests on the GitHub Actions runner filesystem, not power-loss tests and not validation of FadeHost persistent-volume semantics.

### 9. Required external restart-gate design (not yet implemented)

A host-level gate must live outside the same /data volume used by gold_ai_state.json; otherwise the same storage failure can prevent both state persistence and the marker. The gate must default to HOLD / NO START and require an explicit operator release after reconciliation. Minimum contract:

1. Before starting the trading process, the supervisor checks an independently durable gate record. Missing, unreadable, malformed, or unknown gate state means HOLD.
2. A persistence/ambiguous-send failure must request HOLD through a mechanism independent of the bot state volume. If the request cannot be acknowledged, the host must remain stopped and alert the owner.
3. A restart must not clear HOLD. Process restart, container recreation, or host maintenance must preserve it.
4. Release requires authenticated owner action, a recorded reason, verification of the Telegram channels and trade state, and an audited operator event. No automatic timeout or health-check may release it.
5. The gate must cover every process start path, including manual restart, crash restart, deploy/redeploy, and scheduled restart. A bypass path invalidates the control.
6. A drill must prove that the process cannot start while HOLD is set, including when /data is read-only/unavailable and when the bot marker cannot be written.

This is an architecture/acceptance specification only. No FadeHost supervisor API, external control plane, or restart setting has been verified or changed. Do not infer that FadeHost currently supports this gate; verify its actual controls before implementation.

### 10. Staged legacy-to-outbox migration plan

A design-only integration plan is available at docs/integration/LEGACY_BOT_OUTBOX_MIGRATION.md. It defines blocking prerequisites, ledger shadow-write without Telegram delivery, isolated worker crash tests, a private test-channel canary, and a single-sender lifecycle cutover. It explicitly prevents simultaneous legacy/outbox senders, requires owner reconciliation for uncertain sends, preserves the existing Arabic templates and public/VIP rules, and prohibits cutover while an unresolved active trade exists. No runtime integration is enabled by this document.


### 11. Owner reconciliation restores entry reply pointers atomically

A code-review finding showed that resolving an uncertain entry notification as delivered updated the notification row but did not restore its trade_publications entry_message_id. Subsequent lifecycle updates could therefore lose their reply-to-entry target. trade_outbox.resolve_uncertain_as_sent now reads the notification channel/trade/type and, for entry notifications, writes the publication pointer in the same SQLite transaction as the sent acknowledgement. A conflicting pre-existing message ID causes the transaction to roll back. A regression test covers the owner-reconciliation path. This is still an isolated module; no live bot integration is enabled.

The owner-reconciliation regression suite also verifies that a conflicting pre-existing entry publication pointer rolls back both the manual sent acknowledgement and the pointer update, leaving the notification uncertain for manual review.


### VIP lifecycle and report integrity hardening — development branch only

- Invite creation now re-checks the claimed action and subscription state after Telegram creates a join-request link. If the subscription was cancelled/expired or the worker lost its claim during the network call, the action is closed without writing a stale membership row and the newly created link is revoked best-effort.
- After private invite delivery, the subscription is checked again. If it became inactive during the Telegram call, the membership link is cleared and the link is revoked best-effort. The join-request handler continues to independently require the exact intended Telegram user and an active, in-date subscription.
- After a removal API call, the worker re-checks for a newly active subscription. If one appeared while Telegram processed the kick, it queues a fresh invite for that active subscription rather than leaving the paying user permanently outside VIP.
- Added mocked race regression tests for cancellation during invite creation and renewal/new subscription during removal. These do not call Telegram.
- Performance aggregation now rejects known result/points contradictions (e.g. negative TP2/TP3 points, positive SL points, and non-profitable Friday/news protection outcomes) rather than silently publishing misleading statistics.
- Report persistence now validates non-negative profit/loss totals, net = profit - loss, Saudi period boundaries, outcome-count reconciliation, and win-rate reconciliation.
- These changes remain isolated modules; VIP workers and report scheduling are not started by the live bot. Telegram/network/database crash recovery and end-to-end operator tests remain prerequisites. A best-effort invite revoke cannot prove Telegram-side revocation if Telegram is unavailable.


### Payment request expiry and subscription chronology hardening

- Automatic payment-request expiry now applies only to abandoned `pending` requests with no submitted TXID. Requests with a submitted transaction (`needs_review` or `verified_waiting_owner`) are preserved for chain verification and owner review instead of silently expiring after the request TTL.
- Payment confirmation now refuses inconsistent pre-existing subscription chronology: an `expired` row with future dates, or an `active` row whose end time has already passed, blocks confirmation for manual reconciliation rather than scheduling a new package against unreliable dates.
- Added regression coverage for preserving submitted-TXID requests and rejecting expired-status/future-date conflicts.
- This protects payment review records but does not replace an owner review SLA, payment UI, or end-to-end TRON/Telegram operator testing.


### VIP private-message ambiguous delivery handling

- VIP invite private-message delivery now treats only Telegram's explicit `RetryAfter` response as retryable.
- Explicit permanent Telegram errors (`Forbidden`, `BadRequest`, `ChatMigrated`) move the action to `dead` for operator review.
- Generic transport/client exceptions move the action to `uncertain`; the same invite is retained, but the worker will not automatically resend a message that Telegram may already have accepted.
- Added a mocked accepted-then-client-error regression test proving only one private send attempt occurs, plus retained rate-limit retry coverage.
- This is still isolated worker logic. An owner-facing reconciliation UI for uncertain VIP invite deliveries is not implemented, so production activation remains blocked.


### 12. Isolated owner Telegram console and VIP reconciliation

- Added `owner_console.py` with a private-chat-only `/goldadmin` interface. It displays dashboard counts, verified payments awaiting owner decision, and VIP private-invite deliveries in `uncertain`.
- Payment confirmation and rejection are explicit owner button actions; rejection requires a reason. VIP ambiguous delivery offers two explicit owner decisions only when the existing invite link is known, unexpired, and the subscription is currently active: confirm the message was delivered, or authorize one retry after manually confirming it was not delivered.
- Owner reconciliation is enforced again inside `vip_membership.py` against the active owner row and writes an audit event. Uncertain invite-link creation with no known link remains manual-only; no unsafe retry is offered.
- The console is not registered by `bot.py`; this is isolated code and does not become active until a separately approved integration.

### 13. Durable scheduled performance-report delivery

- Schema version 10 adds `performance_report_deliveries`, one idempotent delivery record per saved report.
- `report_scheduler.py` derives the previous completed Saudi daily, Sunday-start weekly, and monthly period for both public and VIP, saves validated aggregates, and queues deliveries idempotently.
- Delivery leases that expire after a possible Telegram send become `uncertain`, never automatically retryable. Explicit Telegram rate limits use bounded backoff; permanent errors become `dead`; generic transport failures become `uncertain`.
- Report delivery acknowledgement updates the delivery row and report sent marker in one SQLite transaction. The Arabic report body is separate from the existing signal/result templates.
- Added tests for idempotent scheduling, successful atomic acknowledgement, ambiguous Telegram acceptance, expired leases, rate-limit retry, and owner-console private-chat authorization.
- Neither the owner console nor report scheduler is started from `bot.py`. Telegram end-to-end testing, owner reconciliation UX drill, scheduler timing/operations approval, and production database migration remain pending.


#### Report dispatch clock

- Daily reports are due from 00:10 Asia/Riyadh for the previous Saudi calendar day.
- Weekly reports are due every Sunday from 00:15 Asia/Riyadh for the previous Sunday-to-Sunday week.
- Monthly reports are due on day 1 from 00:20 Asia/Riyadh for the previous calendar month.
- The maintenance loop may check more frequently; unique report/delivery rows make repeated checks idempotent. Missed schedule windows are not silently backfilled by an unbounded historical scan; an operator must decide how to handle prolonged downtime.


### 14. Owner reconciliation for ambiguous report delivery

- The owner console now lists report deliveries in `uncertain`, with channel, period, and delivery error.
- The owner may mark a report delivered only after checking the target Telegram channel and entering its actual message ID; the report row and delivery row are reconciled atomically and audited.
- The owner may authorize a retry only after checking that the report is absent from the target channel. This is an explicit audited action; no automatic retry is introduced.
- Non-owner access is rejected by the reconciliation API. The owner console remains private-chat-only and is not wired into `bot.py`.


- Operational guidance for the isolated console and report scheduler is documented in `docs/integration/OWNER_CONSOLE_RUNBOOK.md`. It defines owner actions, report timing, ambiguity handling, and prerequisites before any production integration.


- Report metrics are now frozen once a Telegram delivery enters `sending`, `uncertain`, or `sent`. This prevents a later ledger/report refresh from changing the stored figures while the channel may already contain an earlier report. Explicit `retryable` states remain refreshable because Telegram has explicitly rejected the send.



### 15. Owner reconciliation for ambiguous trade notifications

- `trade_outbox.py` now exposes an active-owner-only read path for uncertain trade notifications. It returns a bounded list and rejects support/admin accounts.
- The private `/goldadmin` console displays the trade ID, channel, notification type, short message preview, attempt count, and last error.
- If the message exists, the owner must enter its actual Telegram message ID. For entry notifications, the outbox acknowledgement and channel publication pointer are restored in one SQLite transaction; a conflicting pointer rolls the transaction back and leaves the notification uncertain.
- If the message is absent, the owner may explicitly authorize retry after inspecting the target channel. The action is audited and changes the row to retryable; the console itself does not send the message.
- Pending text-input prompts are cleared when the owner starts a different reconciliation action, preventing a message ID intended for one workflow from being consumed by another.
- Regression tests cover active-owner-only listing, invalid list limits, existing outbox owner reconciliation, and publication-pointer conflict rollback.
- This improves operator reconciliation only. The outbox sender remains disconnected from the legacy `bot.py` lifecycle, and the console remains unregistered. No live message delivery path changed.
- The startup-guard module documentation now accurately distinguishes development-branch wiring from the unmodified FadeHost deployment.


### 16. Startup channel-connectivity message and restart diagnosis

- In the current development-branch `bot.py`, `Application.post_init` calls `test_channels(app)` before starting the market monitor.
- `test_channels` sends the existing text **«قنواتنا متصلة بنجاح»** once to the public channel and once to VIP on every successful application startup. This explains why the two channel messages reappear after a process restart; it is an intentional startup hook, not a trade signal or a market-monitor tick.
- The function catches and logs send errors independently. It does not persist a "connectivity message already sent" marker and does not deduplicate across restarts.
- This code path explains the repeated messages, but it does **not** identify why FadeHost restarted. The restart cause must be correlated with host lifecycle events and process logs (exit code, signal, memory/resource limit, health check, deployment/restart action, or uncaught exception).
- No message template or runtime behavior was changed in this review. A future change to suppress or deduplicate the connectivity notice requires explicit owner approval and should preserve a deliberate manual health-check path.


### 17. Process-restart lifecycle integration tests (fake Telegram)

- Added `test_trade_recovery_integration.py`, using a temporary SQLite database and a fake Telegram transport only.
- The first scenario creates an entry for VIP/public, delivers the VIP message, simulates a worker/process restart by reclaiming the still-pending public message from the durable database, then records TP1 and final TP1_BE result. It verifies both channel publication pointers, TP1 reply targets, exact message templates, final trade state, event persistence, and six delivered notifications.
- The second scenario simulates Telegram accepting an entry message while the client loses the response. It verifies the notification becomes uncertain, a restarted worker does not claim/resend it, owner reconciliation records the actual Telegram message ID, and subsequent TP1 replies target that recovered entry.
- The new test is included in CI compilation and unittest discovery.
- Scope is deliberately isolated: it tests the SQLite ledger/outbox contract with fake transport, not the legacy `bot.py` trading loop, real Telegram channels, or FadeHost. It does not prove production integration or host-level recovery.


### 18. Update/final-result recovery after ambiguous Telegram acceptance

- Extended `test_trade_recovery_integration.py` with two additional process-recovery scenarios.
- TP1 update: persist the lifecycle event and both channel outbox rows, simulate both Telegram sends being accepted, kill the worker before acknowledgements are persisted, expire both durable sending leases, and let the restarted claim operation convert both rows to uncertain. Replaying the update is idempotent: one event, the same two notification IDs, and no automatic second send.
- Final result: commit the closed trade and final outcome before delivery, simulate accepted-but-unacknowledged final sends to both channels, expire both in-flight leases after worker death, and verify restart converts them to uncertain. Replaying finalization leaves the trade closed with its original TP1_BE outcome, exactly two final notification rows, and no automatic resend.
- VIP-only result routing: after recovering a VIP entry publication, the test verifies TP1 and final-result notifications still queue for both VIP and public; VIP replies to its entry message, while public receives the result without a nonexistent reply target.
- Pre-send crash: claim an entry notification and terminate the worker before the Telegram call; after lease expiry, the restarted worker quarantines it as uncertain. Only an active owner who confirms the message is absent can authorize retry; the retry then records the test-transport message ID and restores the entry publication pointer.
- These tests intentionally cover the two-channel behavior: an unresolved row for one channel must not be mistaken for a duplicate of the other channel's still-pending delivery.
- GitHub Actions push run **49211022821** and pull-request run **49211028948** passed compile and the full unittest suite on Python 3.10, 3.11, and 3.12.
- This remains a fake-Telegram/temporary-SQLite integration test of the isolated ledger/outbox. It does not prove real Telegram delivery, FadeHost filesystem durability, or connection of the outbox to the live `bot.py` loop. No production behavior was changed.


### Concurrent worker and stale-acknowledgement safety
- Added a concurrent two-worker claim test using separate SQLite connections and synchronized threads. Exactly one worker may claim a pending notification; the other receives no row.
- Added a late-response test for the manual-retry boundary: after an uncertain first attempt is owner-authorized for retry and a second worker claims it with a new token, the old worker's delayed Telegram acknowledgement is rejected. Only the new token can mark the row sent and persist its message ID.
- GitHub Actions push run **49213277687** and pull-request run **49213283444** passed compile and the complete unit-test matrix on Python 3.10, 3.11, and 3.12.
- These tests validate SQLite claim/token coordination and do not demonstrate multi-process behavior on FadeHost's actual volume or Telegram's real API. The production outbox remains disconnected from `bot.py`.


### Full maintenance-cycle trade delivery regression
- Added a test that exercises the actual isolated `background_jobs.run_maintenance_cycle` orchestration against a temporary SQLite DB and fake Telegram transport.
- It enqueues one public-eligible entry, verifies the worker sends exactly one entry to each channel, persists both Telegram message IDs/publication pointers, and reports the open trade as healthy.
- It runs the maintenance cycle a second time and verifies neither entry is sent again.
- The first CI attempt exposed a fixture-time overlap with the independent scheduled-report worker (the selected timestamp correctly triggered two report sends). The test clock was moved to 00:05 Asia/Riyadh, before the daily report window; no production code change was needed.
- GitHub Actions push run **49213489695** and pull-request run **49213495865** passed compile and unit tests on Python 3.10, 3.11, and 3.12.
- This remains an isolated fake-transport test. It does not start the worker from `bot.py`, use real Telegram credentials, or prove FadeHost deployment readiness.

### 19. SQLite backup/restore filesystem hardening

- Backup source, backup files, and restore targets are required to be regular non-symlink files. A symlinked backup directory is rejected.
- Backup directories are created/restricted to mode `0700`; backup and restored database files use mode `0600`.
- Backup and restore now explicitly read the result of SQLite `PRAGMA integrity_check` and refuse to promote a copy unless it returns `ok`.
- The completed temporary database file is fsynced before atomic replacement, and the containing directory is fsynced after replacement.
- Restore refuses a symlink target even when overwrite is explicitly allowed.
- Added regression coverage for symlink source/directory/target, symlink entries in backup listings, restrictive directory/file permissions, round-trip integrity, and existing retention/overwrite behavior.
- These controls improve local filesystem handling; they do not encrypt database contents, create an off-host copy, protect against a compromised host/root account, or prove FadeHost storage durability. Production backup encryption, off-host retention, access control, and a real restore drill remain mandatory.

- The isolated admin SQLite connector now refuses a symlink database path and applies mode `0600` to the database file on each connection; regression tests verify both new-file and existing-file permission handling.
- These application-level file modes do not replace host account isolation, filesystem encryption, or access controls on the host's `/data` volume. The admin database remains isolated and is not connected to the live bot.


### 20. Payment and referral audit-log data minimization

- The payment-confirmation audit event no longer duplicates the customer's Telegram ID or full TXID; the payment request remains the authoritative record for reconciliation.
- The referral-reward audit event records the reward count and discount percentage without copying both beneficiaries' Telegram IDs into free-form audit details.
- Regression coverage verifies that payment audit details do not contain the TXID, Telegram ID field, or sender/receiver wallet addresses.
- Necessary payment verification fields (TXID, sender/receiver addresses, token contract, amount, and chain metadata) remain in the payment request record for owner reconciliation and accounting; this change does not erase the underlying transaction record.
- The owner-approved retention schedule is now documented in policy v1.1. Its implementation remains outstanding: table/column mapping, safe deletion/erasure workflow, applicable recordkeeping/legal-hold exceptions, encrypted/off-host backups, and access-log review are not yet active.


### 21. Remaining audit-log privacy hardening

- Customer identifiers are no longer duplicated in user-block audit details; the event retains the action and boolean outcome while its target ID is redacted.
- Payment rejection audit details now record only whether a reason was supplied; the authoritative payment request retains the rejection reason for reconciliation.
- Subscription extension/cancellation audit details no longer copy Telegram IDs or free-form reason text. Subscription IDs, state transitions, and timestamps remain available for operational traceability.
- Automated subscription-expiry audit details omit the Telegram ID.
- Chain-verification audit details use the validated, bounded chain-status value rather than the raw provider input.
- The owner console no longer displays raw worker/provider exception text or raw `last_error` values in Telegram. It displays a generic instruction to inspect protected operational logs instead.
- Regression tests cover audit minimization and owner-console error redaction. These changes do not implement log retention or a deletion workflow.

### 22. Retention, erasure, backups, and repository protection

- Added `docs/security/DATA_RETENTION_AND_BACKUP_PLAN.md` as a design-only implementation plan. The class-level durations were subsequently approved in `docs/operations/DATA_RETENTION_AND_DELETION_POLICY.md` v1.1; table/column mapping and implementation gates remain open. No deletion, encryption, or off-host job was enabled.
- Added `docs/security/BRANCH_PROTECTION_BASELINE.md` with recommended `main` and development-branch rules and manual verification steps.
- Branch-protection status is inconclusive: the rulesets listing returned an empty list, but the legacy `main` protection endpoint returned HTTP 403 due to integration permissions. This does not prove protection is disabled. The owner must verify `main` and the development branch manually in repository Settings; no protection setting was changed by this review.
- Backups remain plaintext and local. Encrypted off-host storage, separate key custody, retention/lifecycle controls, and a real restore drill remain release blockers.


### 23. Operational exception-message minimization

- The trade notification worker now stores the exception class and a generic delivery-failure description, not the raw Telegram/client exception message.
- The report scheduler follows the same rule for ambiguous, retryable, and terminal Telegram delivery outcomes.
- Background-job error logging now records the exception type without dumping traceback/exception text for membership, publication reconciliation, and maintenance-cycle failures.
- Added regression tests proving raw exception messages such as simulated transport-response text are not persisted in trade/report delivery records.
- VIP membership worker paths already classify delivery failures by exception type; owner-console display also hides stored raw `last_error` values.
- Detailed provider diagnostics must be captured only in a separately access-controlled, explicitly redacted operational logging system before production activation.


### 24. VIP invite worker-death and join-approval race hardening

- Expired leases for both `sending` and `link_created` invite actions now become `uncertain` even when the invite URL is already saved. A saved link does not prove whether the private Telegram message was accepted.
- Expired invite delivery is no longer automatically reclaimed. Only an explicit owner-reviewed reconciliation can move an uncertain invite to retryable.
- Added regression tests for worker death with a known invite URL in both `sending` and `link_created` states; expired leases remain quarantined and no second worker claims them.
- After Telegram approves a VIP join request, the handler now rechecks the user's currently active subscription inside a write transaction. If cancellation/expiry raced the approval, it marks the membership for manual review, revokes the invite best-effort, and ensures a removal action is pending after the approval.
- If a removal action is already pending, it is reused; if an older removal is already in flight or complete, a new post-approval removal action is queued so an earlier kick cannot be mistaken for a later approval.
- Added a mocked cancellation-during-approval regression test. These tests do not prove Telegram or FadeHost end-to-end behavior.

### 25. Remaining payment/referral and owner-console privacy controls

- Discounted payment-request audit events no longer duplicate the customer's Telegram ID; the payment request remains the authoritative record.
- VIP invite, report-delivery, and trade-notification reconciliation audit events now store decision/boolean metadata rather than free-form operator text, customer IDs, or Telegram message IDs.
- Retry error fields use fixed operational descriptions instead of copying free-form reasons.
- The owner console now requires the owner to type an exact confirmation phrase after manually inspecting the target channel/private chat before authorizing a retry for an uncertain VIP invite, report, or trade notification. A wrong phrase does not trigger a retry.
- Added regression tests for audit data minimization and the explicit retry phrase.
- The referral reward test now exercises the complete path: register referral, submit a payment TXID, verify a solidified official USDT transfer, and prove neither reward exists until owner confirmation; after confirmation, separate 20% rewards are created for both parties.
- These are isolated backend and mocked tests only. No live Telegram account, wallet, production DB, or FadeHost service was used.


### 26. Payment, referral, and owner-confirmation refinements

- Custom discounts are now limited to 1–99%. A 100% discount would create a zero-value payment request that cannot satisfy the positive on-chain transfer checks; the API rejects it before reservation.
- The TRON adapter's Base58Check conversion now counts actual zero bytes correctly. Round-trip tests cover known TRON addresses.
- The owner console requires a second, exact Arabic confirmation phrase for uncertain invite/report/trade retries and expires that prompt after five minutes. A wrong phrase, expired prompt, or refresh cancels the pending retry context.
- Added a full referral lifecycle test: no reward exists before owner confirmation; after a successful mock-verified official USDT transfer and owner confirmation, separate 20% rewards are issued to referrer and referred customer.
- Latest test matrix at PR run **49219830126** passed compile and unit tests on Python 3.10, 3.11, and 3.12.

### 27. Remaining access-control and audit integrity findings

- `set_user_blocked` now treats owner block as VIP access suspension: it cancels queued invite actions and queues removal. Race-safe checks in the isolated VIP worker deny blocked joins, revoke known links, and prevent automatic re-invite even if the block flag is cleared before removal completes. Real Telegram/FadeHost behavior remains unverified because the worker is not wired into the live bot.
- The isolated `discount_referrals.py`, `tron_admin_adapter.py`, owner console, report scheduler, and VIP worker are not wired into the live bot. Their Telegram commands, customer-facing referral-code delivery, and actual payment-provider flow remain untested end-to-end.
- `admin_logs` is append-only by application convention, but the SQLite schema does not currently enforce UPDATE/DELETE denial with triggers, and there is no immutable off-host audit archive. This must be addressed alongside the approved retention policy rather than silently making records undeletable.
- Admin DB file permissions are enforced as `0600`; parent-directory ownership/mode and FadeHost filesystem behavior have not been verified. Backups remain plaintext and local.
- No direct database schema migration, production account data, wallet, live Telegram bot, or FadeHost process was used in these tests.


### 28. Owner block now suspends existing VIP access

- Defined the owner-only block flag as an access suspension, not merely a payment restriction. On the transition to blocked, the backend cancels queued/in-flight invite claims and atomically queues a VIP removal action for the account's current membership/subscription.
- The VIP worker checks blocked status before invite creation, after link creation, immediately before private-message delivery, and after delivery. If a block races an external Telegram call, known links are revoked best-effort and the stale invite action cannot complete as an authorized delivery.
- Blocked users' join requests are declined. If a block races a Telegram join approval already in progress, the post-approval transaction queues removal even when the subscription itself remains active.
- The removal worker revokes all known invite links, removes the member even if their paid subscription is still active, and does not queue an automatic re-invite while the account remains blocked.
- Unblocking only clears the block flag; it does not silently restore VIP access or re-send an invite. The owner must make a separate access decision.
- Added four mocked regression tests for owner block/removal, block during invite creation, blocked join denial, and block during join approval. All tests use a temporary SQLite database and fake Telegram transport.
- GitHub Actions push run **49221801022** and pull-request run **49221806369** passed compile and the full unit-test matrix on Python 3.10, 3.11, and 3.12.
- This is development-branch behavior only. The worker remains disconnected from `bot.py`; no live Telegram account or FadeHost process was used.


### 29. Block/unblock race closure

- A block-generated VIP removal remains authoritative if the owner clears the block flag before the queued removal reaches Telegram. The worker completes the removal and does not auto-reinvite based only on an active subscription.
- Unblock therefore never restores access implicitly, including when it races an already queued removal. The owner must take a separate explicit reactivation action.
- Regression test now clears the block flag before the removal worker runs and verifies the member is still removed with no pending invite.
- Latest code/test head: `84a4ca8ddde43cb83213d358b2d591a75c3d3574`.
- Push run **49222032702** and PR run **49222037096** passed compile and all unit tests on Python 3.10, 3.11, and 3.12.


### 30. TRON provider-error privacy

- `verify_transfer_safely` no longer returns raw TRON provider error bodies to the adapter/caller. Provider failures now return a stable manual-review message; detailed diagnostics require a separately access-controlled, redacted logging path.
- Added a regression test with a simulated provider response containing sensitive echoed text and verified the text is absent from the verification result.
- The TRON verifier remains read-only; owner confirmation is still required to create a subscription. No real provider API key, wallet, or payment was used by this test.


### 31. Owner-console prompt expiry

- Added a five-minute TTL to pending payment-rejection reasons and trade/report message-ID confirmation prompts. Expired, missing, naive-time, or future-dated prompt timestamps are rejected and cleared before the backend action can run.
- Existing uncertain-delivery retry prompts retain their separate exact-phrase confirmation and five-minute TTL.
- Added regression coverage for fresh, expired, missing, and timezone-naive prompt timestamps.
- GitHub Actions push run **49222857544** and pull-request run **49222862839** passed compile and unit tests on Python 3.10, 3.11, and 3.12.
- The owner console remains isolated and is not registered in the live bot.


### 32. External restart HOLD runbook

- Added `docs/operations/EXTERNAL_RESTART_GATE_RUNBOOK.md` as an operator-facing design and drill procedure for an independent HOLD/NO-START control outside the bot process and outside the `/data` volume.
- The runbook defines the fail-closed invariant, required control-plane properties, persistence-incident response, state/Telegram reconciliation, controlled release criteria, and restart-path verification tests.
- It explicitly does not claim that FadeHost has such a control, that the control has been configured, or that any production restart path has been tested. A human-controlled platform procedure is required if the hosting platform cannot provide a durable independent gate.
- The actual sanitized FadeHost state file remains a blocking prerequisite; no production state, migration, merge, or deployment was performed.


### 33. Delivery error persistence hardening

- Defense-in-depth review found that the report/VIP persistence helpers trusted their internal caller to pass an already-redacted error string. The current worker call sites did so, but the persistence boundary itself did not enforce that contract.
- `report_scheduler.py` now persists only a whitelisted exception class paired with a fixed generic report-delivery description, or a fixed generic fallback. It never stores arbitrary caller-supplied error text.
- `vip_membership.py` applies the same rule to uncertain, retryable, and terminal membership-action error fields. Only known exception classes from expected operation prefixes are retained; all other values become a fixed generic label.
- `trade_outbox.py` now enforces the same persistence-boundary rule for retryable, uncertain, and dead trade notifications; raw caller-supplied text cannot be written to `last_error`.
- Added regression tests that pass simulated authorization/header/provider-response secrets directly to all three persistence helpers and verify that no supplied sensitive text is stored.
- The first matrix run exposed a missing safe exception-class allowlist entry for `TimeoutError`; the allowlist was corrected without permitting arbitrary text. At code/test head **dc2835b0ebbe3eba713471f64221fcdea630acb1**, push run **49224678170** and PR run **49224687590** both passed compile and all unit tests on Python 3.10, 3.11, and 3.12.
- These are isolated unit tests; no Telegram account, production database, or FadeHost process was used.

### 34. Payment, referral, trade, and admin audit review

- Reviewed the current admin audit call sites and delivery reconciliation audit payloads on the development branch.
- Current payment-confirmation and referral-reward audit events avoid duplicating customer Telegram IDs, TXIDs, sender/receiver wallet addresses, or provider response bodies. The payment request remains the authoritative evidence record and still contains the chain/payment fields needed for reconciliation.
- Subscription, block, report, VIP, and trade reconciliation events use internal target identifiers and limited decision metadata; free-form rejection/extension/cancellation reasons are not copied into audit details.
- `admin_logs` remains append-only by application convention only. No database-enforced UPDATE/DELETE guard or immutable off-host audit archive was added; the class-level retention policy is now approved, but table-level mapping and a tested erasure/hold workflow must be completed before choosing enforcement behavior.
- Payment evidence must not be deleted until policy v1.1 is mapped to the payment tables/columns and applicable accounting, tax, and dispute exceptions are confirmed. The approved policy preserves applicable statutory periods, including at least six years where Saudi tax-record rules apply.
- Parent-directory ownership/mode, production host access boundaries, backup encryption, off-host retention, and actual restore behavior remain unverified release blockers.


### 35. Additional diagnostic and incident-marker privacy hardening

- `trade_outbox.mark_dead` now uses the same persistence-boundary redaction as retryable/uncertain states. A regression test verifies that arbitrary authorization/provider text cannot be stored when a notification becomes terminal.
- `database_backup.list_backups` no longer returns raw SQLite/filesystem exception text to its caller; invalid entries expose a fixed generic validation message while retaining the backup path needed by the owner to identify the item.
- `state_persistence.write_failure_marker` now writes a fixed generic reason instead of caller-supplied exception text. This prevents filesystem paths, authorization strings, or other exception details from being copied into the marker.
- Bot and market-feed exception logs for Telegram send outcomes, market parsing, and connection failures now log only the exception class, not raw exception messages or tracebacks that may contain provider response/request details. The process still halts on ambiguous Telegram delivery as before.
- Regression coverage added for terminal trade error redaction, backup-list diagnostic redaction, and failure-marker reason redaction.
- Branch-protection verification remains inconclusive: the GitHub rulesets listing returned an empty list, while the branch-protection endpoint for `main` returned HTTP 403 `Resource not accessible by integration`. This connection cannot independently read the legacy branch-protection endpoint, so no claim is made that protection is enabled or disabled. Owner must verify it in repository Settings.
- Validation for this newest code set is pending; do not treat these changes as tested until both push and pull-request Actions complete successfully on the latest head.


### 36. Follow-up diagnostic privacy review — 2026-12-14

- A second call-site pass found remaining traceback exposure in the development bot's persistence-marker failure and startup-state failure logs. These paths now record the exception class without traceback text, avoiding accidental disclosure of filesystem paths or nested exception details.
- tron_verifier.verify_transfer_safely previously returned raw exception messages for not-yet-solidified, rejected-transfer, and invalid-input outcomes. These results now use stable generic reasons; provider response and caller-supplied exception text are not reflected in owner-facing results.
- Added regression tests for all three TRON exception categories. The changes are isolated to the development branch and do not alter payment acceptance rules: only the same verified transfer criteria can produce verified.
- Latest branch head: 7a30e04473b6905dbe4bc3eb826e2668d62cd19f. GitHub Actions push run 49228888572 and pull-request run 49228896510 both passed compile and the complete unit-test matrix on Python 3.10, 3.11, and 3.12.
- Validation was performed by GitHub Actions on the development branch; no live provider, real payment, Telegram, production database, FadeHost, merge, or deployment was used.


### 37. Primary-record free-text and dormant notification-table review — 2026-12-14

- The payment rejection workflow stores an owner-entered rejection_reason in the authoritative payment_requests row, bounded to 500 characters. It is not copied into admin_logs, but remains free text and must be covered by the approved retention/erasure policy. Prefer structured reason codes if free text is not operationally necessary; do not enter secrets or unrelated personal details.
- admin_database schema includes a generic notifications table with message and error columns. No active writer was found in the reviewed payment, owner-console, VIP, report, background-job, and trade modules. Any future writer must define data minimization, safe error handling, owner visibility, and retention before activation.
- Updated docs/security/DATA_RETENTION_AND_BACKUP_PLAN.md to include both findings. No schema, payment behavior, retention duration, or deletion behavior was changed.
- Existing admin_logs immutability remains application-convention only; database-enforced immutability and off-host immutable archiving remain deferred until the approved retention policy is mapped to tables/columns and a compatible erasure/hold workflow is tested.


### 38. Audit hash-chain integrity foundation — 2026-12-14

- Admin database schema is now v11. admin_logs receives previous_hash and audit_hash fields. Existing rows are backfilled in ID order during the transactional v10-to-v11 migration; this creates a baseline only and cannot prove historical pre-migration integrity.
- New audit writes route through admin_database.append_audit_record, which verifies the entire existing hash chain before appending, links each row to the prior digest, and hashes canonical record fields with SHA-256. It refuses to append after any earlier record edit or chain break.
- admin_database.audit_log_integrity_check verifies the full chain and reports the first failing record ID. This is application-level tamper evidence, not tamper-proof storage: a privileged database actor could rewrite the whole chain.
- SQLite triggers require hash metadata on new audit inserts and prevent rewriting the previous_hash/audit_hash columns. They do not block edits to event fields or DELETE, preserving the ability to implement approved erasure/retention; the full-chain verifier detects such edits/deletions. No external signed checkpoint or off-host immutable anchor exists.
- Added tests for normal chain verification, changed-record detection, deleted-middle-record detection, legacy v10 backfill, and refusing to append after a modified latest record. GitHub Actions push run 49230938371 and PR run 49230945687 passed compile and all 257 unit tests on Python 3.10, 3.11, and 3.12.
- No production database was migrated, no FadeHost changes were made, and no audit data was deleted.


### 39. Provider metadata minimization — 2026-12-14

- The payment verification adapter previously preserved unknown provider-supplied chain-status, verification-source, and contract text in payment/audit records.
- Stored values are now normalized to allowlisted labels (`success`, `failed`, `pending`, `needs_review`; `tron_provider`) or fixed safe markers (`unknown`, `unapproved`). A non-official token contract is stored as NULL, while the verification result still fails its existing contract check.
- Added regression coverage proving unknown source/status/contract strings do not enter payment records or audit details. Verification acceptance conditions and owner confirmation remain unchanged.
- GitHub Actions push run 49230938371 and PR run 49230945687 passed compile and 257 unit tests on Python 3.10, 3.11, and 3.12.
- These checks ran only against isolated test databases; no real TRON provider, real payment, or production database was used.


### 40. Audit writer unification and limited database guards — 2026-12-14

- The remaining direct admin_logs inserts in vip_membership.py, report_scheduler.py, and trade_outbox.py now use admin_database.append_audit_record. This closes the alternate write paths that would have bypassed the v11 hash chain.
- The database now requires previous_hash/audit_hash on new admin_logs inserts and prevents updates to those two link columns. Event-field edits and row deletion remain possible and are detectable by the full-chain verifier; they are not blocked pending the retention/erasure decision.
- append_audit_record obtains an immediate write transaction when called outside an existing transaction and allocates the next audit ID while holding the write lock.
- Added tests for missing hash metadata rejection and hash-link rewrite rejection. The complete CI matrix passed: push run 49231319109 and PR run 49231326107; compile and all 258 unit tests succeeded on Python 3.10, 3.11, and 3.12.
- All review changes remain on the development branch. No production database, FadeHost, live Telegram, or TRON provider was used.


### 41. External audit checkpoint architecture — design only — 2026-12-14

- Added an off-host signed checkpoint target to DATA_RETENTION_AND_BACKUP_PLAN.md. The checkpoint contains only database/schema identity, highest audit ID/hash, timestamp, and format version; no customer/payment details.
- Signing key custody is outside the application host; checkpoint storage is a separate security account with independent credentials and immutable/versioned retention. Verification compares the live chain head with the latest signed checkpoint.
- This is documentation only. No signing key, provider, schedule, bucket, upload job, or external anchor is configured. Provider selection, checkpoint cadence, retention, and legal-hold policy remain owner decisions.


### 42. Redeemable discount-code audit minimization — 2026-12-14
- Found that discount-code creation audit details duplicated the actual redeemable code even though the audit target already identifies the discount-code record.
- Changed the event to record only that a code was created, together with discount percentage and usage limit. The code remains available in its authoritative discount_codes record and owner-facing creation result; payment and redemption behavior is unchanged.
- Added a regression test proving the raw code is absent from audit details while the event metadata remains useful.
- No customer data, payment evidence, discount behavior, production database, Telegram, or FadeHost was changed.


### 43. Verification metadata contract documentation consistency — 2026-12-14
- Corrected the record_chain_verification docstring, which still described provider chain-status values as preserved verbatim even though the implementation now stores only allowlisted/normalized values.
- This is a documentation correction only; verification rules, stored data, payment status transitions, and owner confirmation requirements are unchanged.


### 44. Payment evidence least-privilege access — 2026-12-14
- Found that `list_payment_requests` returned complete payment rows, including TXIDs, wallet addresses, customer identifiers, and free-form rejection reason, to owner, admin, and support roles.
- Restricted this full evidence listing to the owner role. Admin and support roles are denied; the owner console continues to work because it is owner-only. No limited support projection is exposed yet.
- Added role-boundary regression assertions for owner/admin/support. Payment submission, TRON verification, owner confirmation, and payment state transitions are unchanged.
- Documented the nullable `payment_requests.notes` column as unused legacy free-text storage; no writer was found. Do not populate it until a purpose and bounded format are approved.

### 45. Customer directory and subscription-list least privilege

- The customer directory list/search functions and bulk subscription listing previously allowed support-role access to customer Telegram identifiers, profile names, and subscription package/entitlement dates.
- These bulk reads now require owner/admin manager roles. Support cannot enumerate or search the customer directory or retrieve bulk subscription records.
- User and subscription listing queries use explicit field projections rather than `SELECT *`, reducing accidental exposure if schema columns are added later.
- No support-safe case lookup is currently exposed. Add one only if a concrete support workflow requires it, with a specific customer/request reference and a minimal allowlisted response.
- Role-boundary regression tests cover support denial and manager access. This is backend/unit-test behavior only; no production admin interface or live bot was changed.

### 46. Backup listing and retention symlink handling — 2026-12-14

- Backup directory listing and retention ordering now use `lstat` metadata rather than following symlinks to their targets.
- Dangling symlinks and stale entries are handled without failing the sort; each candidate still passes regular-file/non-symlink SQLite validation before it is treated as a valid backup.
- Added regression coverage for a dangling symlink in the backup directory. The behavior is local unit-test coverage only; no FadeHost filesystem behavior was inferred.
- Backups remain plaintext and local. Encryption-at-rest, off-host storage, independent credentials, and restore drills remain production blockers. The owner-approved 15-day backup retention target applies only after secure, restorable backups exist.
- Invalid backup listing entries now return only the basename and a fixed validation message; absolute paths and raw filesystem/SQLite diagnostics are omitted. Valid backup paths remain available to the trusted local operator path.

### 47. Retention inventory completeness — 2026-12-14

- Expanded the data inventory to explicitly cover admin identities/roles, VIP invite URLs and action state, discount/referral/reward codes and beneficiary links, and the TRON receiving-address configuration record.
- VIP invite URLs are classified as bearer-like access material: restricted access, no audit/log duplication, and revocation when no longer valid. The receiving address is routing configuration; wallet private keys and service tokens must never be stored in `app_settings`.
- Added these categories to the data inventory. Policy v1.1 now supplies durations for the categories it covers; trade-event/outbox retention still needs a separate owner decision. No automatic expiry or erasure was introduced.

### 48. Trade-event retention and data minimization

- Added trade ledger event details, close reasons, and Telegram publication message IDs as an explicit retention category.
- These are operational/trading records; they must contain only fixed/bounded trading metadata and must not be used for customer support notes, payment evidence, VIP invite links, secrets, or customer free text.
- The exact rendered notification text remains a separate outbox retention item. No trade history deletion or automatic expiry was enabled.


### 49. VIP stale-link revocation on inactive retries — 2026-12-14

- Review found that an owner-authorized retry could reach the invite worker after cancellation/expiry; the inactive-subscription branch previously completed the action without attempting to revoke the already-saved invite URL.
- The development branch now attempts revocation before completion. Successful revocation clears the URL and expiry from the action and matching membership row. Failed revocation keeps the action `uncertain` so it remains visible in the owner's review queue, records a fixed manual-review warning, and marks a pending membership `manual_review`; the saved URL is retained for operator follow-up and no retry is offered while the subscription is inactive.
- A definite rate-limit retry currently reuses its saved invite URL without a complete expiry-aware regeneration guard. If the worker is offline beyond the invite expiry, it may attempt to deliver an expired URL. This is a pre-integration blocker: implement and test safe replacement for expired links and quarantine missing/malformed expiry before enabling the VIP worker.
- Added mocked regression tests for both successful and failed revocation. CI passed on Python 3.10, 3.11, and 3.12.
- Real Telegram revocation behavior, worker activation, and FadeHost operation remain untested. No production integration or deployment occurred.

### 50. Trade-event free-text boundary — follow-up blocker

- `trade_ledger.add_trade_event(details=...)` currently accepts a general dictionary and serializes it to `trade_events.details_json`; `trade_runtime.finalize_trade` accepts a bounded but free-form `close_reason` and stores it in the trade row and event details.
- The current call sites use trading labels/metadata, but the API boundary does not enforce an event-specific key/value allowlist. Therefore the documentation rule that trade events contain only fixed/bounded trading metadata is not fully enforced by code.
- Before runtime integration, define the event-specific metadata schema and controlled close-reason codes, reject arbitrary customer text/URLs/secrets, and add tests for oversized/nested/free-text payloads. No customer data or secrets should be written to these fields.
- This is a development-only integration blocker; no live bot path currently uses this ledger.


### 51. Trade-event metadata schema enforcement — 2026-12-14

- `trade_ledger.add_trade_event` and the independent `trade_runtime._event` boundary now validate metadata against an event-specific allowlist.
- Supported metadata is limited to primitive bounded values for the matching event: signal symbol/direction, publication channel/message ID, target stage, protection code, controlled reason/outcome codes, and recovery source.
- Nested objects, unknown keys, free-form customer text, URLs, secrets, invalid enum types, and oversized serialized metadata are rejected.
- Trade close reasons in both ledger and runtime APIs now require controlled codes (`TP1_BE_PROTECTED`, `TP2_REACHED`, `TP3_REACHED`, `STOP_LOSS`, `EARLY_EXIT`, `FRIDAY_PROTECTION`, `NEWS_PROTECTION`, `MAINTENANCE_CANCELLED`). Existing Telegram message templates are not changed.
- Regression tests cover unknown/free-text/nested/URL fields and invalid close reasons. This closes the application API-boundary gap for these two modules, but the trade ledger/outbox remains unintegrated with live `bot.py`.

### 52. VIP invite retry expiry guard — 2026-12-14

- Owner-authorized retries no longer reuse a saved VIP invite URL after its recorded expiry.
- Expired links are cleared under the current worker claim before a fresh 24-hour join-request link is created; the expired URL is not sent again.
- Missing or malformed expiry metadata is quarantined as `uncertain` and no URL is sent.
- Regression tests cover expired-link replacement and unknown-expiry quarantine. This is development-branch behavior only; the VIP worker remains disabled in the live bot pending private Telegram E2E tests.


### 53. Supplemental FadeHost environment startup hold — 2026-12-14

- Development-branch `bot.py` now honors `GOLD_AI_START_HOLD=1` before token validation, state loading, or Telegram application creation. The process stays alive in a blocked state and does not poll Telegram or generate signals.
- Any non-empty value other than an explicit false value is fail-closed as HOLD. Unit tests cover the flag parser.
- This is a supplemental application-level latch controlled by FadeHost environment configuration outside `/data`. It is **not** an independent platform-level gate: it depends on the deployed code and can be bypassed by an old build or changed start command.
- The operator procedure is documented in `docs/operations/EXTERNAL_RESTART_GATE_RUNBOOK.md`. No FadeHost environment variable or process was changed during this review. The independent host-level HOLD/NO-START requirement remains open.


### 54. Sanitized legacy-state review utility — 2026-12-14

- Added `sanitize_state_review.py`: validates the original JSON with the strict importer, refuses symlink input and overwrite, never modifies the source, redacts Telegram channel/chat keys and message IDs, writes a new mode-`0600` review copy, and fsyncs the output and parent directory.
- Added regression tests for redaction, schema preservation, source immutability, permissions, symlink rejection, and overwrite refusal.
- The review copy is deliberately **not migratable/startable** because Telegram message IDs are placeholders. The actual FadeHost `/data/gold_ai_state.json` remains unavailable; the utility makes safe owner-side preparation possible but does not prove the live state is valid.
- Exact operator command is documented in `docs/integration/LEGACY_BOT_OUTBOX_MIGRATION.md`. No FadeHost terminal or file was accessed.


### 55. FadeHost off-node backup option — owner activation pending

- FadeHost's published App Hosting documentation describes daily backups of `/data`, stored off-node for seven days, at an additional stated price of $2/month per app, subject to a paid plan.
- This is a potential short-window off-node copy, but the documentation reviewed does not establish customer-controlled encryption, independent key custody, immutable retention, or long-term retention.
- Restore stops the app and starts it again if it was running; do not use restore against the live bot during an open trade or without a verified HOLD/NO-START and rollback procedure.
- The feature has not been enabled or tested. Owner must decide whether to purchase/enable it as an interim secondary copy. It does not replace encrypted backup with independent key custody.


### 56. GitHub main-branch protection owner checklist

- Added `docs/operations/GITHUB_MAIN_BRANCH_PROTECTION.md` with the exact ruleset settings and required CI checks: PR-only changes, all three Python matrix checks, conversation resolution, no force-push, and no branch deletion.
- The linked repository metadata reports admin permission, but the available GitHub connection exposes no write action for branch protection/rulesets. Ruleset listing returned empty; the legacy protection endpoint returned 403, so classic protection remains unverified.
- No rule was changed. Owner must apply and verify the ruleset in GitHub Settings before production.


### 57. Historical candle integrity — scope clarification
- `bot.py:load_historical_candles()` rejects non-finite/non-positive OHLC values, inconsistent highs/lows, and any duplicate or missing one-minute interval among the 200 closed bars before analysis starts.
- Regression tests cover a valid contiguous window, a missing minute, and a non-finite price. CI push run **49249396651** and PR run **49249400463** passed all Python 3.10/3.11/3.12 jobs.
- This item covers historical startup data only. Live provider-timestamp candle construction and reconnect-gap pausing are integrated in the development branch as documented below; FadeHost/provider end-to-end behavior remains unverified. Automatic backfill remains disabled pending source-provenance validation.


## Live market-feed continuity integration — development branch

- `bot.py` now consumes the provider UTC timestamp from the normalized BiQuote tick and delegates M1 candle construction to `MinuteCandleBuilder`; local receive time no longer defines candle boundaries.
- The live path ignores stale/out-of-order ticks, detects gaps between historical and live data and across reconnects, and trips `MarketGapGuard`.
- While a gap is unresolved, entry analysis and signal publication remain paused without synthetic candles. Valid ticks continue to reach the active-trade monitor.
- The guard is deliberately not auto-cleared. A controlled application restart after any active trade is resolved reloads 200 contiguous closed historical candles; the first live tick must immediately follow the latest historical minute.
- Automatic BiQuote backfill remains disabled until real provider payload semantics and historical/live source provenance are independently verified. Structural parser tests alone are not sufficient evidence.
- Regression tests cover provider-time candle boundaries, startup gaps, reconnect gaps, no synthetic candles, continued active-trade monitoring while paused, and out-of-order tick rejection.
- FadeHost/provider end-to-end validation remains outstanding. This integration is not production-ready and has not been deployed.


## Repeated unresolved market gaps — follow-up hardening

When the first feed gap has already paused entry analysis, later distinct gaps are now logged as additional diagnostics without attempting to overwrite the original pending interval. This prevents the guard's intentional "different unresolved gap" exception from escaping the tick handler and restarting the market-feed monitor. The original pause remains active; no synthetic candles or new entry signals are allowed. A regression test now exercises two separate gaps in one process and confirms active-trade monitoring continues.


## Provider timestamp is mandatory

The candle builder no longer falls back to `received_at` when `timestamp` is absent or empty. The source/provider timestamp is mandatory for candle boundaries and gap detection; local receive time is diagnostic only. A regression test confirms receive-time-only payloads are rejected.


## Historical candle closed-state validation

The live startup history loader now requires every returned candle record to be an object with an explicit boolean `isOpen` field. Explicitly open bars are skipped; only explicit `false` bars are eligible for analysis. Missing, null, string, numeric, or malformed records fail closed. Regression tests cover ambiguous and malformed records.


Historical startup bars also now require timezone-aware timestamps aligned exactly to a UTC minute. Naive or sub-minute timestamps are rejected rather than silently assumed to be UTC or truncated to a minute.


### Strict historical OHLC types and Telegram log minimization — 2026-12-14
- Historical BiQuote OHLC fields must now be JSON numeric values (int/float); booleans and numeric strings are rejected before conversion. This closes the Python boolean-as-number edge case in historical candle validation.
- The development bot no longer prints saved Telegram channel/message identifiers in startup/signal logs, and ambiguous-delivery/startup-notice errors omit raw channel IDs. The identifiers remain in persistent trade state where they are required for reply threading.
- Regression coverage verifies boolean/string OHLC rejection and that signal logs do not expose configured channel IDs or returned message IDs.
- This is development-branch logging/data-validation hardening only; no Telegram message template, strategy rule, FadeHost setting, or live process was changed.
