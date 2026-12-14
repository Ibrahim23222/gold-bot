# GOLD AI ELITE — Owner Console and Report Operations Runbook

Status: development-only preparation. This document does not authorize registration with the live bot, database migration, merge, or FadeHost deployment.

## Owner console access

- The isolated module is `owner_console.py`.
- The registered command is `/goldadmin`.
- Access requires the configured owner Telegram ID and a private one-to-one chat. Group and channel use is rejected.
- Registration is explicit through `register_owner_console(application, owner_telegram_id)`. The live `bot.py` does not call this function.

## Payment review

1. Requests in `needs_review` are displayed as awaiting TRON verification. The console does not let the owner confirm these.
2. Only `verified_waiting_owner` requests expose Confirm and Reject actions.
3. Confirm re-runs the backend's full checks (TXID, verified amount, official contract, solidification, receiver-wallet snapshot, chronology, discounts, and blocked-user status) inside the owner-only transaction.
4. Reject requires a reason. The backend records the decision and releases any reserved discount/referral redemption according to its existing rules.
5. A confirmed payment creates the subscription and a queued VIP invite action; it does not send a public invite link.

## VIP invite delivery reconciliation

- For an uncertain private-message delivery with a known, unexpired invite and active subscription, inspect the customer's private Telegram chat.
- If the message is present, select **Confirm delivered**. This marks the action complete; it does not send another message.
- If the message is absent, select **Authorize retry** only after checking the chat. This is an explicit, audited owner action and reuses the existing invite link.
- If invite-link creation itself is uncertain and no link was saved, or the link expired or the subscription is inactive, the console offers no automatic action. Inspect/revoke the invite in Telegram and reconcile the underlying subscription manually.
- Never authorize retry merely because a delivery is delayed or the first worker attempt is old.

## Trade notification reconciliation

- The owner console lists uncertain public/VIP trade notifications from the durable outbox, including trade ID, channel, notification type, a short message preview, attempts, and last error.
- Inspect the exact target channel before choosing an action.
- If the message is present, select **Confirm delivered** and enter the actual Telegram message ID. For an entry notification, this also restores the channel's entry publication pointer in the same database transaction. A conflicting existing message ID causes rollback and leaves the notification uncertain.
- If the message is absent, select **Authorize retry** only after checking the channel. This is an explicit, audited owner action; the item becomes retryable and is not sent directly by the console.
- Only an active owner can list or reconcile uncertain trade notifications. Support/admin roles cannot access these controls.
- Do not interpret an old timestamp, a worker timeout, or a missing local acknowledgement as proof that Telegram did not receive the message.

## Performance reports

- Daily: previous Saudi calendar day, due from 00:10 Asia/Riyadh.
- Weekly: previous Sunday-to-Sunday period, due Sunday from 00:15 Asia/Riyadh.
- Monthly: previous calendar month, due on day 1 from 00:20 Asia/Riyadh.
- Each report is generated separately for public and VIP from closed ledger trades with a final-result notification confirmed sent to that channel.
- If a report delivery is uncertain, inspect the target channel. If present, choose **Confirm report sent** and enter the actual Telegram message ID. If absent, choose **Authorize retry** only after verifying absence.
- An expired sending lease becomes uncertain, not retryable. No ambiguous report is automatically resent.

## Preconditions before any production integration

- Obtain explicit owner approval to integrate the isolated console and worker into the live application.
- Back up the production database and verify a tested restore path before schema v10 migration.
- Verify the configured owner Telegram ID matches the immutable active owner row in the target database.
- Verify the bot has only the necessary VIP channel permissions (create/revoke invite links, approve join requests, ban/unban expired members, send private messages).
- Test payment confirmation, rejection, VIP join requests, cancellation, renewal, expiry, report scheduling, Telegram rate limits, accepted-then-timeout outcomes, process restarts, and owner reconciliation against a private test bot and test channels.
- Confirm report wording, schedule, timezone, and channel destinations with the owner.
- Confirm the host-level restart gate and production state compatibility blockers in `LIVE_INTEGRATION_READINESS.md` are resolved separately.

Until every prerequisite is met, keep `owner_console.py`, `report_scheduler.py`, and `background_jobs.py` isolated and do not register or start them from `bot.py`.


## Explicit retry confirmation

- For uncertain VIP invite, report, or trade notification retries, the console now asks the owner to inspect the exact target chat/channel and type this exact phrase:
  `أؤكد أنني فحصت القناة وتأكدت أن الرسالة غير موجودة`
- The phrase is required after selecting **Authorize retry**. A mismatch does not authorize a retry.
- For VIP invites, inspect the customer's private chat; for report/trade notifications, inspect the exact destination channel.
- A known invite URL or expired worker lease is not evidence that the private message was not delivered.


## Account blocking and VIP suspension

- The owner-only block flag is an access suspension. It prevents new payment requests/confirmation, cancels queued invite work, and queues removal of any existing VIP membership.
- The isolated VIP worker rechecks blocked status around invite creation/delivery and declines join requests from blocked accounts. A block racing an approval queues a post-approval removal.
- The removal worker revokes known invite links, removes blocked members even when their subscription period remains active, and does not automatically re-invite them.
- Unblocking does not restore VIP access automatically. A block-generated removal remains authoritative even if the flag is cleared before the worker runs; the owner must make a separate access decision.
- These controls are implemented and mocked-test-covered on the development branch only. The worker is not registered in the live `bot.py`, and real Telegram/FadeHost behavior remains unverified.


## Owner-console prompt expiry

- Payment-rejection reason prompts and trade/report Telegram message-ID prompts expire after five minutes.
- If a prompt expires, the console clears it without performing the requested action. Reopen the owner console and select the action again after inspecting the relevant payment/chat/channel.
- Retry confirmation prompts also expire after five minutes and still require the exact confirmation phrase.


## Delivery error privacy

- Trade, report, and VIP delivery records must contain only bounded operational classifications, not raw Telegram/provider exception bodies, authorization headers, request/response payloads, or credentials.
- The report and VIP persistence helpers now enforce this at the database-write boundary. Known exception classes may be retained with a fixed generic operation label; all unrecognized text is replaced by a generic instruction to inspect a separately protected operational log.
- The owner console does not display raw exception text. Do not copy secrets or customer/payment data into support messages or ordinary operational notes.


## Stale invite cleanup after cancellation or expiry

- If an owner-authorized VIP invite retry reaches the worker after its subscription has become inactive, the worker attempts to revoke the saved invite link before completing the action.
- On successful revocation, the saved URL and expiry are cleared from both the action and matching membership record.
- If Telegram rejects/fails the revocation, the action remains `uncertain` so it stays visible in the owner's invite-review queue, records a fixed manual-review warning, and a pending membership is moved to `manual_review`. The link remains stored for controlled operator follow-up; it is not sent again automatically. The inactive subscription prevents the console from offering a retry.
- A definite Telegram rate-limit retry may reuse the saved invite only while its recorded expiry is still in the future. If the worker resumes after expiry, it clears the expired URL under the current claim and creates a fresh 24-hour join-request link. Missing or malformed expiry is quarantined as `uncertain` and no URL is sent. This behavior has mocked regression coverage; real Telegram behavior still requires private E2E verification.
- This is covered by mocked tests on the development branch. It does not prove real Telegram revocation behavior or production worker operation.


## End-to-end acceptance matrix — not yet executed

The following is the required private-test environment acceptance matrix. Unit tests and mocked transports do not count as completion of these checks.

| Area | Required test | Required evidence / stop condition |
|---|---|---|
| Payment | Customer request → TXID submission → read-only verification → owner confirmation → subscription/action creation | Use a test-only payment flow with no real funds. Confirm exact Telegram account and package before owner approval. |
| Ambiguous Telegram sends | Accepted-then-response-lost, timeout, worker kill during send, expired lease | Verify one send only; state remains uncertain until owner inspection. No automatic duplicate retry. |
| Owner reconciliation | Confirm delivered using the actual Telegram message ID; authorize retry only after inspecting the exact destination | Record exact channel/chat and message ID. A mismatch or conflicting ID must remain quarantined. |
| VIP lifecycle | Join request accepted for intended user only; wrong user declined; expiry, revoke, cancellation, renewal, extension, retry and blocked-user cases | Verify link revocation and member state against Telegram plus the isolated DB. Any failed revocation requires manual review. |
| Reports | Daily/weekly/monthly generation, delivery, definite rejection, rate limit, ambiguous send, owner reconciliation, idempotent rerun | Confirm Saudi timezone, destination, frozen metrics after ambiguous send, and no blind resend. |
| Backup/restore | Backup and restore against an isolated disposable test DB; verify integrity and permissions | Record source/restore hashes and PRAGMA integrity_check; never restore over production during the drill. |
| Worker/process recovery | Worker crash before/during/after Telegram calls; restart with pending/sending/uncertain actions | Verify lease handling, no duplicate send, and correct owner recovery state. |
| Host restart gate | Exercise every FadeHost restart/start path while HOLD is active, then owner release | Must prove external HOLD/NO-START is independent of the bot and /data. This control is not implemented or verified yet. |

All E2E checks require a separate test bot, private test group/channel, isolated database, and owner-approved test identities. No real payment/funds, production public channel, production VIP group, production database, or FadeHost process may be used for these tests. The test bot/channel credentials and sanitized production state are not currently available in this review, so these checks remain pending.
