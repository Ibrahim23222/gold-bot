# GOLD AI ELITE

Telegram XAUUSD signal bot.

## Isolated development foundation

All new payment, administration, ledger, reporting, and backup modules in this branch remain isolated from the live trading bot. `bot.py` is unchanged.

### Included
- Admin database schema v9 with guarded version checks, normalized TXID uniqueness, immutable payment receiver snapshots, monthly report support, discount/referral schema foundations, durable notification outbox, and append-only trade events.
- Admin backend candidate with owner-only blocking, payment rejection, subscription extension and cancellation; discounted payments are checked against the official base price and exact net amount.
- Read-only TRON USDT verifier and authenticated adapter. Discounted payments are verified against their net amount; verification does not activate a subscription, and owner confirmation remains mandatory.
- Idempotent trade ledger and runtime adapter for signal identity, lifecycle events, both-channel updates/results, channel publication records, and one-time final outcomes. Existing message text is passed through unchanged.
- One-use custom discounts, one non-stackable referral reward per customer, and 20% rewards for both referrer and new customer after owner-confirmed payment. Rejected/expired payment requests release reserved discounts.
- VIP membership action queue with private join-request invite links, per-user approval checks, link revocation after approval, and subscription-expiry removal actions.
- Bounded background maintenance orchestrator for payment/subscription expiry, VIP membership processing, and retry-safe trade notification delivery.
- Daily, Sunday-start weekly, and monthly performance aggregation using the Saudi `Asia/Riyadh` calendar. TP1 followed by break-even/protection is counted as a win.
- SQLite backup/restore helpers with integrity checks, atomic file replacement, permissions, and retention controls.

### Validation

Python 3.10+:

```bash
python -m py_compile admin_database.py admin_panel.py tron_verifier.py tron_admin_adapter.py trade_outbox.py trade_ledger.py performance_reports.py database_backup.py discount_referrals.py vip_membership.py background_jobs.py trade_runtime.py
python -m unittest discover -v
```

GitHub Actions runs the compile and unit-test suite on Python 3.10, 3.11 and 3.12.

### Not yet production-integrated
- The admin/payment system, trade ledger, outbox, reports, backup helpers VIP membership worker and maintenance orchestrator are not started by `bot.py` yet.
- Telegram payment UI, starting the VIP membership worker in bot.py, expiry scheduling, outbox delivery worker and report scheduler remain pending.
- Discount/referral business rules are implemented in the isolated backend; payment and referral UI in Telegram is still pending.
- Live trade monitoring still needs a carefully tested adapter that persists state before/after notifications without changing the existing Arabic message templates.
- Backup files are plaintext SQLite. Production requires encrypted/off-host storage, restricted access and tested recovery procedures.
- Smart Early Exit, Friday protection, high-impact news filter, SMC/ICT and VIP D1 chart/report remain pending.

**Do not deploy this branch to FadeHost or merge it into `main` yet.** The live `main` branch and production bot remain unchanged.
