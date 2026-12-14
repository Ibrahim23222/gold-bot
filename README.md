# GOLD AI ELITE

Telegram XAUUSD signal bot.

## Isolated payment/admin foundation — development branch

This branch adds an isolated administration and USDT TRC20 verification foundation. It is **not connected to the live trading bot or Telegram membership lifecycle** and is **not ready for FadeHost deployment**.

Included:
- SQLite administration database schema v5 with guarded version checks, normalized TXID uniqueness, immutable receiving-wallet snapshot per payment request, monthly report-period support, and discount/referral schema foundations.
- Owner-only controls for blocking users, rejecting payments, extending subscriptions, and cancelling subscriptions.
- Read-only TRON USDT verifier and authenticated adapter. Blockchain verification does not activate a subscription; owner confirmation remains mandatory.
- Durable notification outbox with idempotency keys, worker leases, retry backoff, and an explicit uncertain state to avoid blind duplicate sends.
- Offline unit tests for database migration, role restrictions, TRON verification, the adapter, and outbox state transitions.

## Local tests

Python 3.10+:

```bash
python -m py_compile admin_database.py admin_panel.py tron_verifier.py tron_admin_adapter.py trade_outbox.py
python -m unittest discover -v
```

Tests use temporary SQLite databases and fake TRON responses. They do not call live Telegram, TronGrid, or FadeHost.

## Not yet implemented

- Telegram payment UI, VIP invite creation, membership removal, and retry-safe Telegram delivery.
- Full discount/referral business logic, reward eligibility, redemption and non-stacking enforcement. Current schema is groundwork only.
- The notification outbox is not yet wired into bot.py. Trading database integration, trade event persistence, monthly report aggregation and Saudi-time scheduling remain pending.
- Backup/restore automation, operational monitoring, and deployment runbooks.
- Smart Early Exit, Friday protection, high-impact news filter, SMC/ICT integration, and daily VIP D1 report.

Required secrets must be configured through the deployment environment and never committed:
- `GOLD_AI_OWNER_SETUP_SECRET`
- `GOLD_AI_TRON_INTEGRATION_SECRET`
- `TRONGRID_API_KEY` (recommended)

**Do not copy these files to the running FadeHost service yet.** The live `main` branch and production bot remain unchanged.
