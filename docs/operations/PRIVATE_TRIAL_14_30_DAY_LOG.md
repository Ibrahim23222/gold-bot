# GOLD AI ELITE — Private 14–30 Day Trial Log

**Status:** Blank operational record. The trial has NOT started.  
**Purpose:** Record evidence from an isolated, non-production FadeHost service using the dedicated test Telegram bot and test-only destinations.  
**Not authorization:** This log does not authorize production deployment, customer access, real-money payments, or live trading.

## 1. Start criteria

Do not mark Day 1 until every applicable item is verified and recorded:

- [ ] Separate non-production FadeHost service exists; production app and /data remain untouched.
- [ ] Test bot token is configured only in the test service secret manager as BOT_TOKEN; token is not present in GitHub files, workflow inputs, logs, or chat.
- [ ] The development branch defaults to the isolated test destinations. Explicitly set GOLD_AI_CHANNEL_MODE=test, GOLD_AI_TEST_PUBLIC_CHANNEL=@tesr2322, and GOLD_AI_TEST_VIP_CHANNEL=-1005671788645 on the test service. The app must refuse test startup if a known production channel is selected. Production channels require the explicit production mode and must never be set on the test service.
- [ ] Test bot identity and permissions verified; public test destination and private VIP test destination are correct.
- [ ] Test-only configuration prevents any message or invite from reaching production public/VIP channels.
- [ ] Market feed credentials are test-approved and do not place real orders or use customer funds.
- [ ] Persistent storage path, ownership, permissions, and restart behavior verified on the test service.
- [ ] Host-level HOLD/NO-START and rollback path tested for manual start, crash/auto-restart, redeploy, and host/control-plane restart. Application GOLD_AI_START_HOLD alone is insufficient.
- [ ] Test database is disposable and isolated; backup/restore path verified for the test service.
- [ ] If this is a brand-new test service with no state file, GOLD_AI_ALLOW_EMPTY_STATE=1 is set only for that isolated fresh test install; it is not set on production or a service with existing test state.
- [ ] Monitoring and owner/operator availability confirmed.
- [ ] Baseline build SHA, configuration fingerprint (no secrets), start timestamp in UTC, and operator recorded.

**Start timestamp (UTC):** ____________________  
**Test service identifier (non-secret):** ____________________  
**Code SHA:** ____________________  
**Test bot username:** @GoldAIElite_Test_Bot  
**Test public destination:** @tesr2322  
**Private VIP destination:** ____________________  
**Owner approval to start private trial:** ____________________

## 2. Daily evidence log

Use one row per consecutive calendar day. Record numeric counts or a concise status only; never paste secrets, raw state, customer identifiers, TXIDs, wallet addresses, or invite URLs.

| Day | Date (UTC) | Build SHA | Uptime / downtime | Feed gaps / reconnects | Candle continuity | Telegram sends / duplicates | Trade lifecycle checks | Persistence / restart | Incidents / HOLD | Operator |
|---:|---|---|---|---|---|---|---|---|---|---|
| 1 | — | — | — | — | — | — | — | — | — | — |
| 2 | — | — | — | — | — | — | — | — | — | — |
| 3 | — | — | — | — | — | — | — | — | — | — |
| 4 | — | — | — | — | — | — | — | — | — | — |
| 5 | — | — | — | — | — | — | — | — | — | — |
| 6 | — | — | — | — | — | — | — | — | — | — |
| 7 | — | — | — | — | — | — | — | — | — | — |
| 8 | — | — | — | — | — | — | — | — | — | — |
| 9 | — | — | — | — | — | — | — | — | — | — |
| 10 | — | — | — | — | — | — | — | — | — | — |
| 11 | — | — | — | — | — | — | — | — | — | — |
| 12 | — | — | — | — | — | — | — | — | — | — |
| 13 | — | — | — | — | — | — | — | — | — | — |
| 14 | — | — | — | — | — | — | — | — | — | — |
| 15 | — | — | — | — | — | — | — | — | — | — |
| 16 | — | — | — | — | — | — | — | — | — | — |
| 17 | — | — | — | — | — | — | — | — | — | — |
| 18 | — | — | — | — | — | — | — | — | — | — |
| 19 | — | — | — | — | — | — | — | — | — | — |
| 20 | — | — | — | — | — | — | — | — | — | — |
| 21 | — | — | — | — | — | — | — | — | — | — |
| 22 | — | — | — | — | — | — | — | — | — | — |
| 23 | — | — | — | — | — | — | — | — | — | — |
| 24 | — | — | — | — | — | — | — | — | — | — |
| 25 | — | — | — | — | — | — | — | — | — | — |
| 26 | — | — | — | — | — | — | — | — | — | — |
| 27 | — | — | — | — | — | — | — | — | — | — |
| 28 | — | — | — | — | — | — | — | — | — | — |
| 29 | — | — | — | — | — | — | — | — | — | — |
| 30 | — | — | — | — | — | — | — | — | — | — |

## 3. Daily checks

For each day, record PASS / FAIL / NOT RUN and link only to sanitized run IDs or internal evidence references.

- [ ] Service started exactly once; no unexpected restart loop.
- [ ] Correct test bot identity and test destinations confirmed.
- [ ] Feed timestamps are provider UTC; no synthetic candles were generated.
- [ ] Candle continuity and reconnect/gap behavior checked; new-entry analysis pauses across unresolved gaps.
- [ ] Open test-trade monitoring continues safely during feed gaps, if applicable.
- [ ] Signal decisions are recorded in shadow/test mode; no production or customer-facing signal was sent.
- [ ] Entry/TP1/break-even/TP2/TP3/SL lifecycle cases checked when available; no result is inferred from missing evidence.
- [ ] Public daily quota and VIP-only entry/public result routing checked only against test destinations.
- [ ] Ambiguous Telegram send is held for owner reconciliation; no blind retry or duplicate publication.
- [ ] State persists across a controlled test restart; active test trade and publication pointers reconcile.
- [ ] No production secrets, production channels, customer funds, or customer records were used.
- [ ] Any incident or HOLD was recorded and resolved before resuming the affected validation.

## 4. Required scenario matrix

| Scenario | Evidence reference | Result | Notes / defect ID |
|---|---|---|---|
| Startup with test credentials and isolated destinations | — | NOT RUN | |
| 200-candle continuity and provider timestamp validation | — | NOT RUN | |
| Feed disconnect/reconnect with unresolved gap | — | NOT RUN | |
| No signal generation across unresolved gap | — | NOT RUN | |
| Open trade monitoring during feed gap | — | NOT RUN | |
| Entry message delivery | — | NOT RUN | |
| TP1 then break-even/protection result | — | NOT RUN | |
| TP2 result | — | NOT RUN | |
| TP3 result | — | NOT RUN | |
| Stop-loss result | — | NOT RUN | |
| Public two-entry daily quota | — | NOT RUN | |
| VIP-only entry and public result routing | — | NOT RUN | |
| Ambiguous send / no blind retry | — | NOT RUN | |
| Restart recovery / no duplicate signal | — | NOT RUN | |
| Owner reconciliation of uncertain states | — | NOT RUN | |
| Test payment wrong network/contract/receiver/amount | — | NOT RUN | |
| Duplicate and pending TXID handling | — | NOT RUN | |
| Owner payment confirmation and VIP grant | — | NOT RUN | |
| VIP invite expiry/revocation and membership reconciliation | — | NOT RUN | |
| Performance report delivery and retry reconciliation | — | NOT RUN | |
| Backup restore and state reconciliation | — | NOT RUN | |

## 5. Pause, reset, and acceptance rules

Immediately pause the affected test workflow for any state mismatch, missing/corrupt persistence, unresolved market gap, duplicate/uncertain Telegram send, payment mismatch, unauthorized access, credential exposure, missing backup, unexpected production destination, or restart-gate failure.

- Do not blindly retry uncertain sends.
- Do not restart or redeploy the production app to recover the test service.
- Preserve evidence and place relevant records under legal hold if an incident/dispute exists.
- Fix the cause, rerun the failed scenario, and document whether the 14-day consecutive window must restart. A critical failure or unsafe state invalidates the affected evidence window.
- Minimum duration: 14 consecutive days after all start criteria pass. Preferred duration: 30 consecutive days.
- The clock does not run while the service is down, misconfigured, or not monitored.
- Passing this trial is not production approval. Production requires separate review of sanitized production state, durable single-sender ledger/outbox migration, encrypted off-host backups, trusted audit checkpoints, proven host-level HOLD/NO-START, payment/VIP/report acceptance, no active trade during cutover (unless owner-approved reconciled migration), and explicit owner approval.

## 6. Final trial review

**Days completed:** ______ / 14 minimum / 30 preferred  
**Critical incidents:** ______  
**Open defects:** ______  
**Unresolved HOLD conditions:** ______  
**All required scenarios passed:** YES / NO  
**Backup restore evidence:** ____________________  
**Owner decision:** CONTINUE / EXTEND / STOP / REQUEST SEPARATE PRODUCTION REVIEW  
**Owner sign-off and UTC date:** ____________________

No production merge, deployment, live-channel switch, paid access, or real-money operation may be inferred from a completed log. Each requires a separate explicit owner decision.
