# GOLD AI ELITE — Security and Privacy Incident Response Runbook

**Status:** Development-branch operational runbook; not a live incident declaration or proof of provider capability.  
**Scope:** Telegram bot, GitHub repository/Actions, FadeHost app and `/data`, admin SQLite database, payment verification, TRON integration, VIP invite links, backups, and connected operator accounts.

## 1. Objectives and authority

1. Protect customers, funds, credentials, trade-state integrity, and service availability.
2. Contain suspected compromise without destroying evidence or creating duplicate Telegram sends/trades.
3. Preserve active-trade state and payment/accounting evidence.
4. Use the least disruptive containment that is safe for the affected system.
5. Resume service only after reconciliation, recovery validation, and explicit owner approval.

The owner is the incident decision-maker. A designated technical responder may perform only actions already authorized for that incident. No responder may independently merge a PR, deploy, restart FadeHost, change production secrets, move customer funds, approve payments, or release a trading HOLD without explicit owner authorization.

## 2. Severity and activation triggers

| Level | Examples | Immediate posture |
|---|---|---|
| SEV-1 Critical | Bot token or wallet/private key exposure; unauthorized production access; confirmed customer/payment data exfiltration; unauthorized payment confirmation; altered trade state; malicious code deployed | Treat as active compromise. Contain affected credentials/access immediately using provider controls; preserve evidence; trading/payment actions HOLD |
| SEV-2 High | Suspected account takeover; unexpected VIP invite exposure; unexplained admin-role change; database integrity/FK failure; backup exposure; repeated ambiguous sends or unexplained state mismatch | Restrict affected surface, freeze related sensitive operations, investigate before restart |
| SEV-3 Moderate | Limited personal-data exposure with no evidence of broader access; non-critical audit/configuration anomaly; isolated unauthorized access attempt | Preserve logs, restrict access as needed, assess scope and obligations |
| SEV-4 Low | Benign alert, blocked attempt, or confirmed false positive | Record and close with rationale |

Activate this runbook when any trigger is credible; do not wait for proof of exfiltration before containing a potentially exposed credential.

## 3. First 15 minutes — safe response sequence

1. Record UTC discovery time, reporter, affected component, observed symptoms, and incident level. Use an internal incident reference; do not paste secrets, TXIDs, wallet addresses, customer IDs, invite URLs, or raw state into chat/issues.
2. Stop the risky operation, not automatically the whole service. If trade state or Telegram delivery is uncertain, do not retry sends or start a second bot instance.
3. If there is any uncertainty about trade state, payment integrity, credentials, or unauthorized code, place the affected workflow on HOLD. Use a verified host-level stop/NO-START control if available. The application variable `GOLD_AI_START_HOLD=1` is defense-in-depth only and is not a host-level gate.
4. If a production stop/restart is necessary, first reconcile active trade and message pointers and follow the approved external restart-gate runbook. Never stop/restart the live app merely to test a control while a trade is open.
5. Revoke or rotate the specifically exposed credential using its issuing provider: Telegram bot token via BotFather; GitHub token/app authorization via GitHub; FadeHost credentials via FadeHost; TRON/payment integration secrets via the relevant secret manager/provider. Do not rotate unrelated secrets blindly.
6. Preserve available provider audit logs, GitHub Actions run IDs, deployment identifiers, and sanitized error excerpts. Do not download or upload raw production database/state files to GitHub, chat, or issue attachments.
7. Notify the owner through the established private channel. Keep communications factual and avoid naming affected customers in broad channels.

## 4. Credential and access containment

- **Telegram bot token:** Revoke/replace through BotFather; inject the replacement only through the host secret manager. Verify bot identity and channel permissions using the separate test environment before any production reconnection. Never put tokens in repository files, workflow inputs, chat, or logs.
- **GitHub:** Revoke exposed personal access tokens/app credentials; review recent commits, workflow runs, repository collaborators, Actions permissions, and unexpected branch/PR changes. Keep `main` protected and do not merge unreviewed code.
- **FadeHost:** Revoke exposed dashboard/API credentials with the provider; review access sessions and deployment/restart history. Verify whether a provider-level HOLD/NO-START control exists; do not assume an in-process environment variable blocks platform restarts.
- **TRON/payment verification:** Disable or isolate the affected verifier/integration if its credential or trust configuration is suspect. Preserve TXID and reconciliation evidence. Never ask a customer to resend funds as an incident workaround.
- **VIP invite links:** Treat invite URLs as bearer credentials. Revoke affected links using Telegram's supported administrative controls, verify membership/access, and issue replacements only after owner authorization. Do not expose invite URLs in incident records.
- **Operator accounts:** Disable compromised admin access promptly, preserve relevant audit evidence, and require owner reauthorization before restoring access.

## 5. Data exposure assessment

For each incident, determine and record without copying sensitive values:

- Data classes involved: profile fields, Telegram identifiers, payment/TXID evidence, wallet addresses, subscription/referral/discount history, VIP invite URLs, trade state, audit logs, backups, or credentials.
- Whether data was merely accessible, actually viewed, downloaded, modified, disclosed, or deleted.
- Approximate time window, systems/accounts involved, access path, and evidence confidence.
- Whether the incident affects confidentiality, integrity, availability, payment correctness, customer access, or trading decisions.
- Whether legal hold, dispute, fraud review, accounting/tax retention, or a customer/regulator notification assessment is required.

Do not infer a breach solely from an alert. Equally, do not label an incident a false positive until relevant provider and application evidence has been checked.

## 6. Evidence handling and privacy

- Maintain an incident timeline with UTC timestamps, action owner, reason, result, and reference to the provider event/run ID.
- Preserve original provider audit records where possible. Hash exported evidence and store it in a restricted location with separate access; document who collected it and when.
- Redact tokens, private keys, seed phrases, invite URLs, customer identifiers, TXIDs, wallet addresses, and raw state from general-purpose tickets and chat.
- Use a sanitized state review artifact only when necessary and only after the approved sanitizer has been run locally in a controlled environment. The original state file remains untouched.
- Keep evidence access limited to the owner and named responders. Do not use public GitHub issues or PR comments for incident evidence.
- Apply a legal hold to affected records before any retention/cleanup activity. Never run retention cleanup during an active incident.

## 7. Recovery and return-to-service gates

All applicable gates must be evidenced:

1. Root cause is understood or bounded; persistence and unauthorized access paths are closed.
2. Exposed credentials are rotated and old credentials confirmed revoked.
3. Repository code, branch head, workflow history, host deployment version, and runtime configuration are reconciled.
4. Database integrity and foreign-key checks pass on a protected copy; schema version is known.
5. Active trade, trade lifecycle stage, SL/TP/protection state, Telegram message IDs, public daily quota, and last processed candle are reconciled. No open trade may be silently discarded.
6. Telegram send state is reconciled; uncertain sends are manually investigated and never blindly retried.
7. Payment requests, TXID uniqueness, receiving address, token contract/network, owner confirmations, and VIP membership/invite state are reconciled.
8. A verified backup and tested rollback/restore path exist. A plaintext local backup alone is not sufficient for a security-sensitive recovery.
9. Host-level HOLD/NO-START behavior is proven for manual start, auto-restart, crash restart, redeploy, and host/control-plane restart. The in-process startup latch does not satisfy this gate.
10. Monitoring and an operator are available for the controlled restart.
11. The owner explicitly authorizes one controlled start and records the decision.

If any gate fails, remain on HOLD. Do not run legacy JSON/direct Telegram sender and SQLite outbox sender concurrently.

## 8. Notifications and external obligations

The owner must assess, with qualified Saudi legal/privacy advice where required, whether the event triggers customer, platform, regulator, law-enforcement, contractual, or payment-provider notification duties and applicable deadlines. This runbook does not determine legal reportability or replace legal advice. Record the assessment, decision-maker, date, and rationale without placing personal data in broad incident records.

Customer communications, if required, must be accurate, limited to confirmed facts, explain protective actions, and provide a monitored contact route. Do not speculate about cause, scope, or affected individuals.

## 9. Post-incident closure

- Complete a root-cause analysis and identify control failures, not just the immediate symptom.
- Record impact, timeline, containment, credential rotation, data classes, recovery evidence, notifications assessment, and owner acceptance.
- Add regression tests or monitoring for the confirmed failure mode.
- Review retention holds and release them only after the owner confirms the legal/operational need has ended.
- Verify that temporary evidence copies are stored or disposed of according to the incident hold and retention policy.
- Keep corrective actions open until independently verified. A green unit-test run alone does not close an operational incident.

## 10. Tabletop exercise checklist

Run this exercise in a non-production environment; do not use production credentials or customer data.

- [ ] Simulated Telegram bot token exposure: demonstrate revocation, secret replacement procedure, and test-bot identity check.
- [ ] Simulated GitHub credential compromise: demonstrate access review, token revocation, branch/PR review, and workflow audit.
- [ ] Simulated uncertain Telegram send: demonstrate no automatic retry and owner reconciliation.
- [ ] Simulated state-file mismatch: demonstrate HOLD, sanitized review path, and no raw-state upload.
- [ ] Simulated payment-verification anomaly: demonstrate TXID uniqueness and manual owner review without approving a payment.
- [ ] Simulated VIP invite leak: demonstrate link revocation and membership verification.
- [ ] Simulated backup exposure/corruption: demonstrate containment, key revocation procedure, and restore decision.
- [ ] Record elapsed time, missing access, failed steps, and corrective actions.

**Current implementation boundary:** This document is a runbook only. No incident has been declared, no credentials have been rotated, no FadeHost setting has been changed, no customer has been contacted, and no production database or service has been modified.
