# GOLD AI ELITE

Telegram XAUUSD signal bot.

## Isolated development foundation

All new payment, administration, ledger, reporting, backup, and diagnostic-analysis modules in this branch remain isolated from the live trading bot. `bot.py` is unchanged.

### Included
- Admin database schema v9 with guarded version checks, normalized TXID uniqueness, immutable payment receiver snapshots, monthly report support, discount/referral tables, durable notification outbox, append-only trade events, and VIP membership actions.
- Admin backend with owner-only blocking, payment rejection, subscription extension and cancellation; discounted payments are checked against the official package base price and exact net amount.
- Read-only TRON USDT verifier and authenticated adapter. Verification checks the solidified transaction, official token contract, recipient, exact six-decimal amount, and execution receipt. Verification does not activate a subscription; owner confirmation remains mandatory.
- One-use custom discounts, non-stackable referral rewards, and separate 20% rewards for both referrer and new customer after owner-confirmed first payment. Rejected/expired requests release reserved discounts and referral rewards.
- VIP membership worker with private join-request invite links, per-user approval checks, link revocation after approval, lease-safe delivery, scheduled-start deferral, renewal-safe removal, cancellation removal, and re-invitation after extending an expired subscription.
- Analysis engine diagnostics for regular/hidden bullish/bearish RSI divergence using confirmed pivots. Divergence flags are returned as metadata only; existing entry conditions are unchanged pending backtesting.
- Idempotent trade ledger and runtime adapter for signal identity, lifecycle events, both-channel updates/results, channel publication records, and one-time final outcomes. Existing message text is passed through unchanged.
- Bounded background maintenance orchestrator for payment/subscription expiry, VIP membership processing, and retry-safe trade notification delivery.
- Daily, Sunday-start weekly, and monthly performance aggregation using the Saudi `Asia/Riyadh` calendar. Reports count a trade only after its final result was delivered to that channel, including public results for VIP trades whose entry signal was not published publicly. TP1 followed by break-even/protection is counted as a win.
- SQLite backup/restore helpers with integrity checks, atomic file replacement, restrictive local file permissions, and retention controls. Backups are plaintext and are not production-ready.

### Validation

Python 3.10+:

```bash
python -m py_compile admin_database.py admin_panel.py tron_verifier.py tron_admin_adapter.py trade_outbox.py trade_ledger.py performance_reports.py database_backup.py discount_referrals.py vip_membership.py background_jobs.py trade_runtime.py analysis_engine.py market_candles.py
python -m unittest discover -v
```

Latest GitHub Actions validation: **92 unit tests passed** (prior to the new market-candle tests; latest run will be shown by GitHub Actions). on Python 3.10, 3.11 and 3.12.

### Not yet production-integrated
- The admin/payment system, trade ledger, outbox, reports, backup helpers, VIP membership worker and maintenance orchestrator are not started by `bot.py` yet.
- Telegram payment UI, starting the VIP membership worker in `bot.py`, expiry scheduling, outbox delivery worker and report scheduler remain pending.
- Discount/referral business rules are implemented in the isolated backend; payment and referral UI in Telegram is still pending.
- Live trade monitoring still needs a carefully tested adapter that persists state before/after notifications without changing the existing Arabic message templates.
- Backup files are plaintext SQLite. Production requires encrypted/off-host storage, restricted access and tested recovery procedures.
- Smart Early Exit, Friday protection, high-impact news filter, SMC/ICT and VIP D1 chart/report remain pending.
- RSI divergence is diagnostic only and has not been backtested as a signal filter.
- A standalone UTC minute-candle builder validates ticks, rejects out-of-order data, and reports missing-minute gaps without creating synthetic candles. It is not connected to the live market feed; signal generation must remain paused until real missing history is restored.

**Do not deploy this branch to FadeHost or merge it into `main` yet.** The live `main` branch and production bot remain unchanged.
