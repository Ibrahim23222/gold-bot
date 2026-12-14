# GOLD AI ELITE — Controlled Live-Trial Readiness

Status: preparation checklist only. This document does not authorize merge, deployment, live-channel canary, or trading activation.

## Current decision

The branch has passing automated tests, but it is **not production-ready**. A controlled trial must begin in a private test bot/channel first. Do not route paid/public/VIP signals through this branch until all blocking checks below are evidenced and the owner approves the cutover.

## Trial duration and release rule

- Run the controlled private test for at least **14 consecutive days**; the preferred target is **30 days**.
- The duration starts only after the private test environment, test credentials, baseline evidence, and hard-stop controls are in place.
- Passing time alone never authorizes release. All required tests must pass, critical issues must be closed, no unresolved hard-stop condition may remain, and the owner must give separate explicit approval before paid subscriptions or production live trading begin.
- Any critical failure or unsafe state pauses the trial; resolve the cause and repeat the affected validation before counting the evidence as acceptable.


## Owner actions required

1. **Actual trade state:** Export a review-only sanitized copy of `/data/gold_ai_state.json` from FadeHost using the documented `sanitize_state_review.py` command. Keep the original untouched. Share only the sanitized output; do not share the bot token or raw state.
2. **Private test Telegram environment:** Create/use a separate test bot and private test channels (not @GoldAIElite or the VIP production group). Add the bot with only the permissions required for sending and reading join requests during the relevant tests. Supply the test bot token only through the hosting secret manager, never in chat or GitHub files.
3. **FadeHost evidence:** Confirm the actual persistent mount path, file ownership/mode, restart behavior, and whether a host-level HOLD/NO-START mechanism can block every automatic/manual/deploy restart path. The in-process `GOLD_AI_START_HOLD` is not a substitute.
4. **Payment test evidence:** Use a dedicated test wallet/low-value controlled transaction only after the test TRON provider credentials and receiving address are configured privately. Verify wrong network, wrong token contract, wrong receiver, wrong amount, duplicate TXID, pending/unconfirmed transaction, and owner confirmation. Do not use customer funds for testing.
5. **Operational acceptance:** Confirm the owner can access the private owner console and can reconcile uncertain payment, VIP invite, report, and trade notification states.

## Engineering gates before a live-channel trial

- Validate the sanitized production state against the current schema; reconcile active trade, targets/protection stage, message IDs, last signal candle, and public daily quota. No active trade may be silently dropped.
- Prove the external restart gate and rollback/restore procedure on a non-production FadeHost service.
- Integrate the durable SQLite trade ledger/outbox as the **single** sender for entries, TP/protection updates, and final results. The current `bot.py` still sends directly to Telegram and writes JSON separately; a crash between remote acceptance and local state persistence can still cause a duplicate or lost lifecycle transition.
- The development-branch `bot.py` now uses provider UTC timestamps, `MinuteCandleBuilder`, and `MarketGapGuard`; unresolved startup/reconnect gaps pause new-entry analysis without synthetic candles, while valid ticks continue monitoring an open trade. This code integration is covered by unit tests, but actual BiQuote payload/session semantics and FadeHost reconnect/restart behavior still require private end-to-end validation. Automatic historical backfill remains disconnected and disabled pending source-provenance verification. Do not generate signals across an unresolved gap.
- Complete real Telegram end-to-end tests for entry, TP1, break-even protection, TP2, TP3, SL, public quota, VIP-only entry/public result, ambiguous send, restart recovery, and owner reconciliation.
- Complete private payment/VIP/report end-to-end tests. These modules remain isolated from `bot.py`.
- Establish encrypted off-host backup and perform a restore drill. Existing SQLite backups are plaintext/local; the optional FadeHost daily backup service has been deferred by owner decision.
- Confirm the startup connectivity notice remains opt-in. `GOLD_AI_SEND_STARTUP_NOTICE=1` sends the existing message during a deliberate check; normal restarts do not post it.

## Trial sequence

1. Private test service, trading disabled: validate startup, storage, feed timestamps, 200-candle continuity, reconnect behavior, and owner console.
2. Shadow mode: compare candidate signals and trade lifecycle state without publishing or placing trades.
3. Private-channel canary: enable one controlled test event path, then verify both-channel routing, replies, exact Arabic templates, duplicate prevention, and restart recovery.
4. Payment/VIP/report drills using test accounts and controlled test transactions.
5. Owner reviews all evidence and explicitly authorizes a separate production cutover. Require no active trade during lifecycle cutover, or an owner-approved reconciled migration.

## Hard stop conditions

Any missing/invalid state, active-trade mismatch, market-data gap, persistence error, uncertain Telegram send, duplicate TXID, payment mismatch, missing backup, or unverified restart gate means HOLD. Never automatically retry an uncertain Telegram send, never bypass a failed gate, and never run legacy and outbox senders together.

## Current repository boundary

All work remains on `codex/gold-ai-elite-integration`. PR #1 stays draft/open/unmerged. No change is made to `main`, FadeHost, production environment variables, production channels, production wallet, or the live bot by this checklist.
