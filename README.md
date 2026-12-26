# GOLD AI ELITE

Telegram XAUUSD signal bot.

## Isolated development foundation

The administration, payment, trade-ledger/outbox, reporting, backup, and VIP-worker modules remain isolated from the live trading lifecycle. The development branch `bot.py` includes fail-closed persistence/startup controls and provider-timestamp market continuity monitoring; the live FadeHost copy remains unchanged.

### Included

- Admin database schema v11 with guarded version checks, normalized TXID uniqueness, immutable payment receiver snapshots, monthly reporting, discount/referral tables, durable notification outbox, append-only trade events, and VIP membership actions.
- Admin backend with owner-only sensitive controls; discounted payments are checked against the official package base price and exact net amount.
- Read-only TRON USDT verifier and authenticated adapter. Verification does not activate a subscription; owner confirmation remains mandatory.
- One-use custom discounts, non-stackable referral rewards, and separate 20% rewards for both referrer and new customer after owner-confirmed first payment. Rejected/expired requests release reserved discounts and referral rewards.
- VIP membership worker with private join-request invite links, per-user approval checks, link revocation after approval, lease-safe delivery, scheduled-start deferral, renewal-safe removal, cancellation removal, and re-invitation after extending an expired subscription.
- Analysis engine diagnostics for regular/hidden bullish/bearish RSI divergence using confirmed pivots. Divergence flags are metadata only; existing entry conditions are unchanged pending backtesting.
- Idempotent trade ledger and runtime adapter for signal identity, lifecycle events, both-channel updates/results, channel publication records, and one-time final outcomes. Trade/event/outbox writes are committed atomically per lifecycle operation; Telegram entry acknowledgement and its publication pointer are also committed together. Existing message text is passed through unchanged.
- Owner-only audited backend actions and an isolated private owner console for reconciling uncertain Telegram notifications. The console is not registered or started by `bot.py`.
- Bounded background maintenance orchestrator for payment/subscription expiry, VIP membership processing, retry-safe trade notification delivery, and a read-only integrity report that flags missing lifecycle notifications, uncertain/in-flight sends, and entry-publication mismatches without inventing message text or resending uncertain messages.
- Daily, Sunday-start weekly, and monthly performance aggregation using the Saudi Asia/Riyadh calendar. Reports count a trade only after its final result was delivered to that channel, including public results for VIP trades whose entry signal was not published publicly. TP1 followed by break-even/protection is counted as a win.
- SQLite backup/restore helpers with integrity checks, atomic file replacement, restrictive local file permissions, and retention controls. Backups are plaintext and are not production-ready.
- Read-only legacy JSON-state validator, ledger reconciliation preview, and fail-closed startup preflight. The preflight blocks missing state by default and blocks malformed/incomplete state; a fresh install requires explicit operator opt-in. None of these tools migrate or rewrite state. The fail-closed preflight is called by this development branch's `bot.py`; the live FadeHost bot has not been updated.
- UTC minute-candle builder and market gap guard. They reject out-of-order data, report exact missing-minute intervals, and structurally validate candidate backfill without synthetic candles.
- BiQuote feed contract preserves provider UTC quote timestamp separately from local process receive time. The BiQuote OHLC backfill adapter requests exact 1m ranges and rejects incomplete, duplicate, open, or malformed bars. The documented M1 history is a rolling window of up to 300 bars and may combine upstream sources; no per-bar source provenance is exposed.
- GitHub Actions compile and unit-test matrix for Python 3.10, 3.11, and 3.12.

### Validation

Run locally:

```bash
python -m py_compile admin_database.py admin_panel.py tron_verifier.py tron_admin_adapter.py trade_outbox.py trade_ledger.py performance_reports.py database_backup.py discount_referrals.py vip_membership.py background_jobs.py trade_runtime.py analysis_engine.py market_candles.py market_feed_contract.py market_data.py legacy_state_importer.py state_reconciliation.py startup_guard.py market_gap_guard.py biquote_history.py
python -m unittest discover -v
```

The latest recorded CI run completed successfully on Python 3.10, 3.11, and 3.12. See the repository's GitHub Actions history for the commit-specific result.

### Deferred strategy preparation

A documentation-only SMC/ICT future-phase brief is stored at `docs/future/SMC_ICT_PREPARATION.md`. It contains no strategy code, schema changes, runtime hooks, or signal filters. SMC/ICT remain deferred and require separate explicit owner approval before implementation or activation.

### Not yet production-integrated

- The branch `bot.py` calls the fail-closed startup preflight and uses the provider-timestamp candle builder plus market-gap guard. The admin/payment system, trade ledger/outbox sender, reports, backup helpers, VIP membership worker, maintenance orchestrator, and automatic backfill adapter are not started by it. The live FadeHost copy is unchanged.
- The branch `load_state()` now blocks malformed/incomplete/unknown state instead of continuing without an active trade. Missing state blocks unless `GOLD_AI_ALLOW_EMPTY_STATE=1` is explicitly set for a verified fresh install. A sanitized real FadeHost state-file validation is still required before deployment.
- The reconciliation preview is read-only; no production state file has been tested and no JSON state has been imported into SQLite.
- Provider UTC timestamps now define live candle boundaries in the development bot. Stale/out-of-order ticks are ignored, unresolved gaps pause new-entry analysis without synthetic candles, and valid ticks continue monitoring an already-open trade. Actual BiQuote payload semantics, historical/live source provenance, market-session behavior, and FadeHost end-to-end recovery still require external validation; automatic backfill remains disabled.
- Telegram payment UI, owner uncertain-send UI, report schedule/message format, and end-to-end integration remain pending.
- Autonomous startup recovery and process-kill/restart tests around Telegram's network acceptance boundary remain required. Ambiguous sends still require owner reconciliation and are never auto-retried.
- Smart Early Exit, Friday protection, high-impact news filter, and VIP D1 chart/report remain pending.
- **SMC/ICT are intentionally postponed to a separate future phase.** Their specifications may be prepared independently, but no SMC/ICT runtime logic or signal conditions may be integrated or activated until explicit owner approval.
- RSI divergence is diagnostic only and has not been backtested as a signal filter.
- Backup files are plaintext SQLite. Production requires encrypted/off-host storage, restricted access, and tested recovery procedures.

**Do not deploy this branch to FadeHost or merge it into `main` yet.** The live `main` branch and production bot remain unchanged.


### Isolated Telegram test-channel check

The script `telegram_test_channel_check.py` verifies that the dedicated test bot can access both test channels and is an administrator. It does not send messages, start market data, load trade state, or use the production channel configuration.

Run it from a trusted local environment after installing `requirements.txt`:

```bash
export GOLD_AI_TEST_BOT_TOKEN="YOUR_TEST_BOT_TOKEN"
python telegram_test_channel_check.py
```

The test token must belong to `@GoldAIElite_Test_Bot` and must never be committed, pasted into chat, or stored in a public file. The test channel IDs are isolated in this script:
- Public test channel: `-1005654636122`
- VIP test channel: `-1005671788645`

Do not run the production `bot.py` as a test harness: it starts market monitoring and trade-state handling. This check is deliberately read-only and separate from the live bot.
