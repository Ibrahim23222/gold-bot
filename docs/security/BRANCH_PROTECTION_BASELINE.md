# GitHub Branch Protection Baseline

Status: recommendations only. Repository settings have not been changed by this document.

## Current finding

The current verification is inconclusive. The rulesets listing returned an empty list, but the legacy branch-protection endpoint for `main` returned HTTP 403 due to integration permissions. This does not prove that legacy protection is disabled. The connected GitHub actions available to this workflow do not expose a reliable branch-protection read/write operation, so the owner must verify both branches manually in repository Settings.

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
