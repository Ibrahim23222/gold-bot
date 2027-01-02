# GitHub main-branch protection — owner setup checklist

Status: owner action required. This repository review connection can read repository metadata and CI, but it cannot change repository protection settings.

## Required rule for `main`

In GitHub open **Ibrahim23222/gold-bot → Settings → Rules → Rulesets → New ruleset → New branch ruleset** (or the classic Branches protection page if the repository still uses classic rules).

Configure:

1. Name: `Protect main — GOLD AI ELITE`.
2. Enforcement status: **Active**.
3. Target branches: include only `main`.
4. Require a pull request before merging.
5. Require the following status checks:
   - `unit-tests (3.10)`
   - `unit-tests (3.11)`
   - `unit-tests (3.12)`
6. Require conversation resolution before merging.
7. Block force pushes.
8. Block branch deletion.
9. Include administrators / do not configure a bypass actor for routine direct pushes. If an emergency bypass is unavoidable, keep it restricted to the repository owner and record its use.

Do not require signed commits unless the owner has first configured and tested the signing workflow for all contributors.

## Verification evidence

After saving, reopen the ruleset and confirm it is Active, targets `main`, and lists the three matrix checks. Open a test pull request or inspect the branch page to verify the required checks appear before merge. Do not merge the development PR merely to test the rule.

## Current review limitation

- The repository metadata reports the linked account has admin permission.
- The available GitHub integration exposes repository reads but no branch-protection/ruleset write action.
- The rulesets listing returned an empty array.
- The legacy `main` branch-protection endpoint returned HTTP 403 (`Resource not accessible by integration`), so legacy protection status could not be verified.
- No protection rule was changed by this review. Owner must apply and verify the rule in GitHub Settings.
