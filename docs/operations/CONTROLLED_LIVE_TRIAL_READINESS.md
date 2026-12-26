# GOLD AI ELITE — Controlled Live-Trial Readiness

Status: preparation checklist only. This document does not authorize merge, deployment, live-channel canary, or trading activation. The 14–30 day clock has NOT started.

## Current decision

The branch has passing automated tests, but it is **not production-ready**. A controlled trial must begin on a separately deployed non-production service with the dedicated test bot and isolated test channels. Do not route paid/public/VIP production signals through this branch until all blocking checks below are evidenced and the owner separately approves production cutover.

## Trial duration and release rule

- Run the controlled private test for at least **14 consecutive days**; the preferred target is **30 days**.
- The duration starts only after the private test environment, test credentials, baseline evidence, and hard-stop controls are in place.
- Passing time alone never authorizes release. All required tests must pass, critical issues must be closed, no unresolved hard-stop condition may remain, and the owner must give separate explicit approval before paid subscriptions or production live trading begin.
- Any critical failure or unsafe state pauses the trial; resolve the cause and repeat the affected validation before counting the evidence as acceptable.


## Owner actions required

1. **Actual production trade state (production cutover gate, not needed to start an isolated test-only service):** Before any production migration/cutover, create a review-only sanitized copy of `/data/gold_ai_state.json` using the documented `sanitize_state_review.py` command. Keep the original untouched. Never share the raw state, bot token, or customer/payment identifiers. The sanitized artifact has not yet been created or validated.
2. **Test Telegram environment — partially complete:** The dedicated test bot `@GoldAIElite_Test_Bot` and separate test public channel `@tesr2322` plus a private VIP test group exist. Bot admin permissions were verified. GitHub Actions successfully tested outbound delivery to both channels and inbound updates from private, public-test, and VIP-test contexts. This does not prove the test token is configured in FadeHost, and it does not complete trade-lifecycle/payment/VIP end-to-end drills. For the 14–30 day trial, keep all traffic on non-production test destinations; never add production channels or customer groups.
**Fresh test-state safeguard:** for a brand-new disposable test service only, set `GOLD_AI_ALLOW_EMPTY_STATE=1` if the test service intentionally has no state file yet. Never set this on the production app or on a test service that contains an existing test trade/state file; otherwise startup must validate and restore the existing test state.

**Test-only routing configuration:** the development branch now supports explicit `GOLD_AI_CHANNEL_MODE=test`. The separate test service must set `GOLD_AI_CHANNEL_MODE=test`, `GOLD_AI_TEST_PUBLIC_CHANNEL=@tesr2322`, and `GOLD_AI_TEST_VIP_CHANNEL=-1005671788645`, plus the test bot token in `BOT_TOKEN`. Test mode refuses to use known production destinations. The development branch now defaults to the isolated test destinations; production channel routing is used only when GOLD_AI_CHANNEL_MODE=production is explicitly set. Do not set production mode on the test service.

3. **FadeHost test-service evidence — blocking:** Create/use a separate non-production FadeHost service (do not overwrite the production app), configure only test credentials through its secret manager, and confirm persistent mount path, file ownership/mode, restart behavior, and whether a host-level HOLD/NO-START mechanism blocks every automatic/manual/deploy restart path. The in-process `GOLD_AI_START_HOLD` is not a substitute. No FadeHost settings or services have been changed by this review.
4. **Payment test evidence — blocking:** Use a dedicated test wallet/provider environment and a controlled low-value test transaction only after credentials and receiving address are configured privately. Verify wrong network, wrong token contract, wrong receiver, wrong amount, duplicate TXID, pending/unconfirmed transaction, and owner confirmation. Do not use customer funds or production wallet credentials.
5. **Operational acceptance — blocking:** Confirm the owner can access the isolated test owner console and can reconcile uncertain payment, VIP invite, report, and trade notification states. These modules are not yet integrated into the live trading bot.

## Engineering gates before a live-channel trial

- Validate the sanitized production state against the current schema; reconcile active trade, targets/protection stage, message IDs, last signal candle, and public daily quota. No active trade may be silently dropped.
- Prove the external restart gate and rollback/restore procedure on a non-production FadeHost service.
- Integrate the durable SQLite trade ledger/outbox as the **single** sender for entries, TP/protection updates, and final results. The current `bot.py` still sends directly to Telegram and writes JSON separately; a crash between remote acceptance and local state persistence can still cause a duplicate or lost lifecycle transition.
- The development-branch `bot.py` now uses provider UTC timestamps, `MinuteCandleBuilder`, and `MarketGapGuard`; unresolved startup/reconnect gaps pause new-entry analysis without synthetic candles, while valid ticks continue monitoring an open trade. This code integration is covered by unit tests, but actual BiQuote payload/session semantics and FadeHost reconnect/restart behavior still require private end-to-end validation. Automatic historical backfill remains disconnected and disabled pending source-provenance verification. Do not generate signals across an unresolved gap.
- Complete real Telegram end-to-end tests for entry, TP1, break-even protection, TP2, TP3, SL, public quota, VIP-only entry/public result, ambiguous send, restart recovery, and owner reconciliation.
- Complete private payment/VIP/report end-to-end tests. These modules remain isolated from `bot.py`.
- For the isolated test-only 14–30 day trial, use disposable test data and a verified test-service backup/rollback path. Before production cutover, establish encrypted off-host backup with independent key custody and perform an isolated restore drill. Existing SQLite backups are plaintext/local; FadeHost daily backups remain deferred.
- Confirm the startup connectivity notice remains opt-in. `GOLD_AI_SEND_STARTUP_NOTICE=1` sends the existing message during a deliberate check; normal restarts do not post it.

## Owner setup guide

Use `docs/operations/FADEHOST_PRIVATE_TEST_SERVICE_SETUP.md` to create the isolated test service and inject only the test bot token and test-channel configuration. The guide does not change the production app. The 14-day clock remains stopped until the owner completes the start criteria and records approval.

## Trial sequence

1. Private test service, trading disabled: validate startup, storage, feed timestamps, 200-candle continuity, reconnect behavior, and owner console.
2. Shadow mode: compare candidate signals and trade lifecycle state without publishing or placing trades.
3. Private-channel canary: enable one controlled test event path, then verify both-channel routing, replies, exact Arabic templates, duplicate prevention, and restart recovery.
4. Payment/VIP/report drills using test accounts and controlled test transactions.
5. Owner reviews all evidence and explicitly authorizes a separate production cutover. Require no active trade during lifecycle cutover, or an owner-approved reconciled migration.

## Hard stop conditions

Any missing/invalid state, active-trade mismatch, market-data gap, persistence error, uncertain Telegram send, duplicate TXID, payment mismatch, missing backup, or unverified restart gate means HOLD. Never automatically retry an uncertain Telegram send, never bypass a failed gate, and never run legacy and outbox senders together.

## Current repository boundary

All work remains on `codex/gold-ai-elite-integration`. PR #1 stays draft/open/unmerged. No change is made to `main`, FadeHost, production environment variables, production channels, production wallet, or the live bot by this checklist. The GitHub `main` branch was observed as not protected at the latest review; branch-protection enforcement remains an owner-side security action because this workflow cannot change repository administration settings.


## Verified evidence and current trial gate — 2026-12-15

### Already completed
- Dedicated Telegram test bot and separate test destinations created by the owner; bot admin access verified.
- Outbound test messages delivered to both test channels and confirmed received by the owner.
- Inbound private-message, public test-channel, and VIP test-channel updates received and acknowledged by the isolated Telegram test workflow.
- GitHub Actions unit suite: 334 tests passed on Python 3.10, 3.11, and 3.12 at code/test head `fcbd07d35422ae54bc920313f7b345817fad5fdb` (run `49432659599`).

### Still blocking the 14-day clock
- A separate non-production FadeHost service has not been configured or evidenced; the test bot token has not been verified in that service's secret manager.
- No end-to-end test has yet exercised real market feed startup/reconnect and full trade lifecycle on that service.
- The external host-level HOLD/NO-START and rollback behavior are unproven.
- Test TRON provider/wallet setup and payment/VIP/report owner-console drills remain outstanding.
- The 14-day clock must start only after these private-test prerequisites and monitoring are recorded. If an unsafe state or critical failure occurs, pause and restart the affected validation window; do not count calendar time while the service is not actually under test.

### Explicit distinction
The private 14–30 day engineering trial is not customer-facing production trading and must not use customer funds or production Telegram channels. Passing it is necessary evidence, not automatic permission to merge, deploy to production, accept payments, or begin paid signals.
