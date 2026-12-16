# Legacy Bot to Durable Trade Outbox Integration Plan

Status: design only. No runtime integration or activation is authorized by this document.

## Objective and safety boundary

Move the existing XAUUSD lifecycle from direct Telegram sends plus JSON-only trade state to the SQLite trade ledger and durable notification outbox without changing signal rules, trade levels, public quota policy, or Arabic message templates.

The migration must have exactly one notification sender for each lifecycle event. The legacy bot and outbox worker must never both publish the same event. The change must remain disabled until the owner has reviewed the actual FadeHost state file and the external restart gate has been implemented and tested.

## Existing source contracts

- trade_runtime.create_signal_record atomically creates the trade, immutable creation event, and VIP plus optional public entry notifications.
- trade_runtime.enqueue_trade_update atomically records an event and queues the same exact message for VIP and public.
- trade_runtime.finalize_trade atomically finalizes the trade, records final events, and queues final results for both channels, including public results for VIP-only entries.
- trade_outbox claims notifications with leases, records successful sends and publication message IDs atomically, and moves expired in-flight sends to uncertain rather than retrying them automatically.
- Owner-only reconciliation can confirm an uncertain send as delivered or explicitly authorize a retry after manually verifying it was not delivered.
- The legacy bot currently sends directly and stores message IDs in JSON. It does not use the SQLite ledger/outbox.

## Required integration sequence

### Phase 0 — prerequisites (blocking)

1. Obtain a sanitized copy of the actual /data/gold_ai_state.json; validate it with the current importer and startup guard. Do not use synthetic fixtures as a substitute.
2. Confirm the actual FadeHost persistent path, file permissions, restart behavior, and file/directory fsync semantics.
3. Implement and drill the independent host-level HOLD/NO-START gate described in LIVE_INTEGRATION_READINESS.md. A marker stored on the same /data volume is insufficient.
4. Back up the current JSON state and document a tested rollback procedure. No migration is allowed while an active trade is unresolved.
5. Verify the bot's configured channel IDs and the existing message IDs by owner inspection. Never infer delivery from a failed client call.

### Phase 1 — ledger shadow-write, no Telegram delivery

1. Add a stable lifecycle adapter that maps the existing active_trade fields to a ledger trade ID and stable event keys.
2. On a candidate entry, write the ledger trade and outbox rows transactionally but keep the outbox worker disabled. The legacy bot remains the sole sender during this phase.
3. Compare ledger state with JSON state after every entry, TP/protection transition, and close. Any mismatch sets HOLD and requires owner reconciliation.
4. Shadow mode must not create a second Telegram send, alter channel order, change templates, or change public quota behavior.
5. Test duplicate callback/replay of each lifecycle event. Stable idempotency keys must return the original event/notification only when the payload matches exactly; conflicting payloads must fail closed.

### Phase 2 — isolated outbox worker tests

1. Test claim lease, worker crash before send, Telegram definite rejection, timeout before acceptance, accepted-then-response-lost, successful response then worker crash before acknowledgement, and lease expiry.
2. Definite rejection may become retryable only when the Telegram API response proves non-acceptance. Network timeout, connection reset, process kill during request, and lost response are uncertain.
3. On uncertain delivery, do not resend. Require owner channel inspection and audited reconciliation.
4. Verify mark_sent stores the Telegram message ID and entry publication pointer in one database transaction. A conflicting message ID must roll back both writes.
5. Verify the worker sends exact stored message text; it must not regenerate, normalize, trim, or translate the Arabic template.

### Phase 3 — one-channel canary, controlled and reversible

1. Only after shadow parity and worker tests pass, use an explicit feature flag to route one test-only channel/event through the outbox. The other channel remains in legacy mode only if a single-event idempotency boundary prevents duplicate sends.
2. Prefer a private test channel, not the production public or VIP channel. No production canary without separate owner approval.
3. Verify entry reply IDs, result reply IDs, final delivery, retry policy, owner alerts, and restart recovery.
4. If any send becomes uncertain or state diverges, set external HOLD. Do not fall back to legacy sending automatically.

### Phase 4 — lifecycle cutover

1. Require no active trade, or complete an owner-approved one-time migration of the active trade including entry, levels, next target, protection stage, candle identity, channel message IDs, and public quota state.
2. Persist the ledger trade ID and migration identity before enabling the outbox sender.
3. Atomically disable legacy direct entry/result sends before enabling the outbox worker. There must be no interval with both senders active.
4. Make SQLite ledger/outbox the authoritative lifecycle record. JSON may retain a minimal recovery pointer, but it must not independently drive duplicate Telegram sends.
5. Preserve the current rules: VIP receives every entry; public receives at most two entry signals per Saudi date; public still receives results for VIP-only trades; TP1 followed by protection/break-even counts as a win.
6. Preserve all existing Arabic message templates byte-for-byte.
7. Monitor reconciliation and outbox integrity before considering any removal of legacy compatibility code.

## Stable event/idempotency mapping

| Lifecycle action | Required stable key shape | Required invariant |
|---|---|---|
| Entry | XAUUSD:<UTC candle identity> | One trade per signal candle; identical replay is idempotent; conflicting replay blocks |
| TP1 / protection | trade:<id>:tp1 and trade:<id>:protection:<stage> | Target and protection stage advance once only |
| TP2 / protection | trade:<id>:tp2 and trade:<id>:protection:<stage> | No regression or duplicate stage transition |
| Final result | trade:<id>:final:<outcome> | Exactly one final outcome; conflicting finalization blocks |
| Per-channel delivery | <event key>:vip / <event key>:public | Independent channel status; no blind resend of uncertain rows |

Actual event keys must be reconciled with the existing database uniqueness constraints before implementation. The table is a design contract, not a claim that every listed key is already wired into bot.py.

## Acceptance tests before cutover

- Restart at every boundary: before ledger commit, after ledger commit, before Telegram call, during Telegram call, after Telegram acceptance, after receiving message ID, before outbox acknowledgement, and after acknowledgement.
- Process-kill and restart tests prove there is no duplicate trade, lifecycle event, or automatic duplicate Telegram message.
- Telegram accepted-then-client-error always becomes uncertain and never automatically retryable.
- VIP/public entry delivery obeys the existing Saudi-day quota exactly; final results reach both channels even when the public entry was suppressed.
- Entry and result messages preserve existing templates and reply-to behavior.
- Owner reconciliation is authenticated, audited, and tested end-to-end.
- External HOLD prevents every host restart path until explicit owner release.
- Real sanitized FadeHost state passes validation and the rollback drill succeeds.
- Python 3.10, 3.11, and 3.12 CI passes; separate operator acceptance tests pass.

## Explicit non-goals

This plan does not change the analysis strategy, SL/TP distances, entry-zone logic, public quota, Arabic message templates, or channel permissions. It does not implement SMC/ICT, Smart Early Exit, Friday protection, news filtering, or VIP D1 reports. Those remain separate approved workstreams.

## Release gate

No production code cutover, merge, or FadeHost deployment until every blocking prerequisite and acceptance test is complete and the owner explicitly approves that separate release action.


## Sanitized legacy-state review copy

A review-only utility is available at `sanitize_state_review.py`. It validates the source with the strict legacy importer, never modifies the source, redacts every Telegram chat/channel key and message ID under `active_trade.message_ids`, and writes a new file with mode `0600`. It refuses symlink sources and existing output files.

On the FadeHost app terminal, after confirming that reading the file is safe and without restarting the app, an operator can run:

```bash
python sanitize_state_review.py /data/gold_ai_state.json --output /data/gold_ai_state.sanitized-review.json
```

Download and share only the generated `gold_ai_state.sanitized-review.json` for schema/semantic review. **This copy is not suitable for migration or startup** because Telegram message identifiers are placeholders. Keep the original file unchanged and protected. If the utility reports a validation error, do not edit the original to make it pass; preserve it for owner review. No FadeHost file was accessed or created during this code review.
