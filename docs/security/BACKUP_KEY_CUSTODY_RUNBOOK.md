# Encrypted Backup Key Custody Runbook

Status: design/runbook only. No key has been generated for a deployed environment, no secret has been entered into FadeHost, and no external storage or key-management service is configured.

## Non-negotiable separation

- The backup encryption key must never be committed to Git, stored in SQLite, written to logs, included in backup metadata, or uploaded beside the encrypted backup.
- Do not send the key in Telegram, email, support tickets, screenshots, or ChatGPT.
- A copy of the encrypted backup without its key is not recoverable. A key without the matching backup is not sufficient for recovery.
- Keep the recovery key in a dedicated secret manager or an independently protected offline password vault, separate from the backup storage account and the application host.
- Restrict recovery access to the minimum authorized owner/operator identities and enable account MFA. Record who can recover the key, not the key itself.

## Before first operational use

1. Select the backup destination and verify that its account, region, access controls, retention, versioning, and deletion behavior meet the approved requirements. This selection is deferred until the owner chooses a provider and accepts its cost.
2. Generate a fresh 32-byte key in a trusted operator-controlled environment. Do not generate it on a shared host or in application startup.
3. Store the key and a human-readable key version/creation record in the independent secret vault. Never store the key version record with customer data or the backup object if it reveals secret material; a non-secret key identifier is acceptable.
4. Configure the application secret only after the destination and restore procedure are ready. The implementation now supports a version-2 envelope with a non-secret key ID and a caller-supplied keyring mapping key IDs to base64 keys. Version 1 remains readable with the legacy `GOLD_AI_BACKUP_ENCRYPTION_KEY`. The code does not fetch keys from a vault, wrap per-backup data keys, or rotate keys automatically; the application/operator must supply the correct keyring from an independent secret vault.
5. Create an encrypted backup, upload only the ciphertext, then download it into an isolated recovery environment.
6. Verify ciphertext SHA-256, decrypt with the independently recovered key, run SQLite integrity and foreign-key checks, confirm schema compatibility, and reconcile application-level records before declaring recovery successful.
7. Record the drill result, key identifier, backup identifier, schema version, and operator approvals. Never record the key itself.

## Recovery and loss scenarios

- If the key vault is unavailable, stop. Do not replace the key or overwrite backups; restore access to the existing key through the vault's recovery process.
- If the key is suspected exposed, restrict access and prepare a controlled re-encryption/rotation migration. Do not simply replace the environment variable: older backups would become unreadable.
- If a backup checksum fails, quarantine it and use another verified version. Do not attempt to repair ciphertext.
- If authentication/decryption fails, verify the backup identifier and key version through the protected vault. Do not weaken authentication checks.
- A restore must target an isolated path/database first. Never restore over the active database as part of a routine drill.

## Rotation requirement before production

Version 2 now carries a non-secret key ID authenticated as AES-GCM additional data. The restore API accepts a controlled keyring, while version 1 remains compatible with the legacy single-key path. This enables an operator-controlled transition between key IDs, but it is not an automatic rotation service. Before production rotation, test restoration of backups encrypted under every retained key, define how the application securely receives the keyring, and document retirement only after the retention window and recovery obligations are satisfied. Keep old keys until every backup that depends on them has expired or been safely re-encrypted.

## Current decision

External storage, managed key services, FadeHost backup features, paid plans, and all other paid services remain deferred. This runbook does not authorize subscriptions, uploads, secret configuration, scheduler activation, retention pruning, or production deployment.
