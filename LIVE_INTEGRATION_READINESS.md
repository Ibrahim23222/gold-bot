# Live Integration Readiness Review

Review scope: isolated development branch only. This document does not authorize merging, deployment, or changes to the running FadeHost bot.

## Current boundary

- `bot.py` remains unchanged and does not start the admin database, trade ledger, outbox worker, VIP worker, report scheduler, backup jobs, or market-candle builder.
- `market_data.py` remains the BiQuote SignalR subprocess; its JSON now includes a validated UTC `received_at` value. This is process receive time, not a verified provider/exchange timestamp.
- `market_feed_contract.py` validates symbol, finite positive bid/ask/mid, spread ordering, and timezone-aware receive time.
- `market_candles.py` is still an independent utility and is not wired to the live feed.
- Existing Arabic signal and result templates must remain byte-for-byte unchanged.

## Confirmed integration blockers

### 1. Market feed contract does not yet support safe candle-builder integration

The current `market_data.py` JSON payload contains symbol, bid, ask, and mid, but omits the `received_at` timestamp that the same callback already computes. The candle builder requires a timezone-aware tick timestamp and validates bid/ask/mid. The current `bot.py` instead assigns the local process clock when it aggregates ticks.

Required before integration:
- Preserve a provider timestamp only if BiQuote's actual payload contract is verified; otherwise use the explicit `received_at` field honestly labelled as process receive time.
- The feed contract now validates finite positive bid/ask/mid and bid <= ask before forwarding. Reconnect-gap detection, trusted historical backfill, and pausing signal generation remain unimplemented.
- Detect reconnect gaps and pause new signal generation until genuine historical candles fill the gap.
- Do not create synthetic candles and do not infer that BiQuote offers adequate historical backfill without a verified API contract and tests.

### 2. Trade runtime operations span multiple database transactions

`trade_runtime.create_signal_record` creates the trade, appends the creation event, and enqueues channel notifications through separate calls. `finalize_trade` closes the trade, records an event, then enqueues final notifications. These operations are idempotent in important places, but they are not one atomic transaction.

Required before live integration:
- Crash-injection tests now cover failure during entry outbox enqueue and final-result enqueue; retrying the same idempotent operation repairs missing notifications without changing signal identity or message text.
- This is caller-driven recovery only. An autonomous startup/reconciliation worker is still required, and tests must expand to failures after every individual channel enqueue and Telegram acknowledgement boundary.
- Prefer a single transaction for trade state, lifecycle event, and outbox insertion where feasible.
- Ensure final-result delivery remains queued independently for VIP and public, including public results for VIP-only entries.

### 3. Telegram delivery has an unavoidable ambiguous-send window

The outbox correctly moves expired in-flight sends to `uncertain` rather than automatically retrying them. However, a future worker must distinguish definite Telegram rejection from an ambiguous timeout/disconnect after Telegram may have accepted the message.

Required before live integration:
- Only mark an item retryable when failure is known to be pre-acceptance/definite.
- Mark ambiguous outcomes `uncertain`; never auto-resend them.
- Add owner-only reconciliation for uncertain rows (confirm sent with Telegram message ID, or explicitly authorize retry after checking the channel).
- Persist publication message IDs only after confirmed delivery and test crash/restart windows.

### 4. Existing live trade state is not yet reconciled with the new ledger

The current bot stores its active trade and channel message IDs in its existing JSON state file. The new SQLite ledger is separate. A migration must reconcile the active trade, target/protection stage, candle identity, channel message IDs, and last-signal marker before enabling either system.

Required before live integration:
- The read-only validator and malformed-state unit tests are in place. Next, run it against an actual copied state file from FadeHost (without exposing secrets) and compare its preview with the live trade before any migration.
- Fail closed on malformed, incomplete, or conflicting state; do not silently start with no active trade.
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
