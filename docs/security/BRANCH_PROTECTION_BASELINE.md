# GitHub Branch Protection Baseline

Status: recommendations only. Repository settings have not been changed by this document.

## Current finding

The latest repository API check reported `main.protected = false`, and the repository rulesets endpoint returned an empty list. The legacy branch-protection detail endpoint is not accessible to the connected integration (HTTP 403). Together, the available evidence indicates no active ruleset and no branch protection flag on `main`; the exact settings still require owner verification in GitHub Settings. The connected GitHub actions available to this workflow do not expose a branch-protection write operation, so this control cannot be enabled from this workflow.

## Recommended rules for `main`

- Require changes through a pull request; prohibit direct pushes except a deliberately documented emergency process.
- Require the Python test workflow to pass before merge, including the Python 3.10, 3.11, and 3.12 jobs.
- Require the branch to be up to date with its base before merge.
- Require conversation resolution before merge.
- Block force pushes and branch deletion.
- Do not permit bypass for routine administrators; if GitHub plan/settings cannot enforce this, document the exception and compensate with protected credentials and review.
- Require an independent approval if a second trusted reviewer is available. Do not configure an approval count that makes a solo-maintained repository permanently unmergeable.

## Recommended rules for the development branch

- Block force pushes and deletion.
- Require the same compile/unit-test checks.
- Prefer pull-request-based changes and keep the production branch as the only deployment source.
- Keep the PR draft until live integration prerequisites, private Telegram end-to-end tests, and owner approval are complete.

## Manual owner checklist

1. Open repository **Settings → Rules → Rulesets** (or **Branches**, depending on the GitHub UI).
2. Create a branch ruleset targeting `main`.
3. Configure the requirements above using the actual workflow/check names shown by GitHub.
4. Create a separate ruleset for the development branch if desired.
5. Save and then verify the ruleset summary and a non-destructive test that direct updates/force pushes are blocked.
6. Do not use the merge button or deploy to FadeHost as part of this verification.

Branch protection is a repository-level control. Workflow YAML permissions such as `contents: read` do not enable branch protection.


## Latest verification — 2026-12-15

- `GET /branches/main` returned `protected: false`.
- `GET /rulesets` returned an empty list.
- Branch-protection detail read returned HTTP 403 for the connected integration; no write action is available here.
- **Owner action remains open:** create and verify a ruleset targeting `main` using the checklist above. Do not merge PR #1 or deploy as part of this action.
