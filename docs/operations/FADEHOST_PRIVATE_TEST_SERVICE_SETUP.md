# GOLD AI ELITE — FadeHost Private Test Service Setup

**Status:** Owner-operated setup checklist. No FadeHost app has been created, changed, stopped, or deployed by this document.  
**Goal:** Prepare a separate non-production service for the 14–30 day private trial without touching the current production app.

## 1. Non-negotiable isolation

- Create a separate FadeHost app/service for the test branch. Do not change the production app's repository branch, start command, secrets, persistent volume, or environment variables.
- Select repository branch: codex/gold-ai-elite-integration.
- Keep production service running as-is. Do not restart, redeploy, or change it.
- Test bot: @GoldAIElite_Test_Bot.
- Test public channel: @tesr2322.
- Test VIP channel ID: -1005671788645.
- The test bot must not be added to production public/VIP destinations.
- Do not use customer records, customer funds, production wallet credentials, or production invite links.

If FadeHost does not support a separate app/service under the current account, stop here. Do not repurpose the production app to simulate isolation.

## 2. Test-service environment variables

Set these only in the new test service's private environment/secret settings:

| Variable | Value / rule |
|---|---|
| BOT_TOKEN | Token for @GoldAIElite_Test_Bot only; never place it in GitHub files, chat, or logs |
| GOLD_AI_CHANNEL_MODE | test |
| GOLD_AI_TEST_PUBLIC_CHANNEL | @tesr2322 |
| GOLD_AI_TEST_VIP_CHANNEL | -1005671788645 |
| GOLD_AI_ALLOW_EMPTY_STATE | Set to 1 only for a brand-new disposable test service with no state file; otherwise leave unset |
| GOLD_AI_SEND_STARTUP_NOTICE | Leave unset; startup connectivity notices are opt-in and not needed for the trial |

The development branch's config.py defaults to the isolated test channels. Production channels are selected only by explicitly setting GOLD_AI_CHANNEL_MODE=production; never set production mode on the test service.

Do not copy any production bot token, production wallet secret, TRON integration secret, or production database into the test service.

## 3. Initial state and storage

- Use a separate disposable persistent volume for the test service.
- Confirm the actual mounted data path, ownership, directory permissions, file permissions, and write/fsync behavior.
- If this is a brand-new test service with no state file, set GOLD_AI_ALLOW_EMPTY_STATE=1 only for the first intended empty test initialization. Once a test state file exists, remove the flag and validate state on every subsequent start.
- Never point the test service at the production /data volume or copy raw production gold_ai_state.json into it.
- Record a sanitized service identifier and non-secret build SHA; do not record credentials or customer identifiers.

## 4. Safe first start

1. Verify the service branch and environment variables before starting.
2. Confirm the bot identity is @GoldAIElite_Test_Bot and that both destinations are the test destinations.
3. Confirm the test service has no production token, wallet, database, or volume attached.
4. Start only the test service.
5. Verify logs show state validation and market-feed startup; do not infer success from process status alone.
6. Confirm any messages appear only in the test destinations.
7. Check 200 closed historical candles, provider UTC timestamps, and no synthetic candles.
8. Exercise a feed disconnect/reconnect and confirm new-entry analysis pauses across unresolved gaps.
9. Verify the app does not publish the startup connectivity notice during normal restart.
10. Record the start timestamp in UTC and baseline build SHA in PRIVATE_TRIAL_14_30_DAY_LOG.md only after all start criteria pass.

## 5. HOLD and recovery

- Use a proven FadeHost-level HOLD/NO-START mechanism if available. The application GOLD_AI_START_HOLD variable is defense-in-depth only and cannot block every platform restart path.
- Test HOLD behavior only on the separate test service.
- Test rollback and restore using test data only.
- If storage, state, market feed, or Telegram delivery is uncertain, pause the affected test and do not blindly retry sends.
- Never use a test-service failure as a reason to restart or modify the production service.

## 6. Trial clock

The 14-day minimum / 30-day preferred clock starts only after all start criteria in PRIVATE_TRIAL_14_30_DAY_LOG.md pass, the test service is running, the owner has approved the test start, and daily evidence collection is active. Time spent configuring the service does not count.

This is an isolated signal-delivery and operational trial, not production release. It does not accept real payments or authorize paid/public/VIP production signals.

## 7. Current blocker

This workflow cannot access the user's FadeHost dashboard or secret manager. Therefore the separate test app, secret injection, storage checks, host-level HOLD tests, and first start must be performed by the owner in FadeHost. Never send the bot token or other secrets in chat. Once the test service is running, only sanitized run IDs, status summaries, and non-sensitive evidence should be used for review.
