# Fork and release runbook

## Branch model

`main` is a pristine mirror of upstream `main`. Keep it aligned with upstream. Make upstream contributions on `feat/*` or `fix/*` branches created from `main`. Do not add local deployment changes to `main`.

`integration` is the release staging line. It was created from deploy commit `776d6ce` and retains deploy ancestry. Create local-only changes as `fork/*` from `integration`. Merge completed work into `integration` with merge commits so the original branch ancestry stays visible. Do not squash away that history. Upstream feature branches do not carry this file by design.

Keep the inventory below current as branches land, are replaced, or are retired. Verify a branch's actual diff and ancestry before using this table as an implementation checklist.

## Current feature and fix branches

| Branch | Scope | Dependencies and migration notes |
| --- | --- | --- |
| `feat/booking-email-review` | Submit missed or partial booking email for consent-gated AI review, inspect structured flight and stay reservations, and choose what to import | Depends on structured booking review and its email AI setup. Migration lineage includes `0054_booking_review`. |
| `feat/calendar-subscriptions` | Persistent calendar feeds, settings, credentials, filters, and privacy handling | Depends on calendar and received-email history. It adds `0051_calendar`. Deploy-only `0054_merge_email` joins diagnostics revision `0053_email` with the calendar and received-email history at `0053_merge`. Deploy-specific AI joins later at `0055_deploy_ai`, followed by further deployment joins through `0058_deploy_usage`. |
| `feat/easyjet-parser` | EasyJet Europe confirmation parsing and mixed-operator leg separation | Parser-only work. No schema migration. |
| `feat/email-ai-provider` | Email AI retry cycles and atomic quota reservations | Depends on opt-in email AI settings and usage. Review migration ancestry including `0053_email_ai`, `0053_ai_usage`, and deployment joins. |
| `feat/email-diagnostics` | Received-email processing details, filtering and extraction trace outcomes, expandable UI details, and an optional private rotating JSONL log | Depends on received-email metadata and parser pipeline. It adds revision `0053_email` and deploy-only merge `0054_merge_email`. |
| `feat/marriott-stays` | Marriott hotel confirmations, forwarded plain-text alternatives, and separate reporting for new and existing stays with trip links | Uses the shared stay and expense importers. Parser version 46 on integration triggers a rescan. No schema change. |
| `feat/parser-fixtures` | Parser sample approval safeguards and archive race fix | Depends on the private sanitized parser sample archive and retention. Samples are opt-in, and only approved examples can be exported. Review `0053_parser_samples` and the deployment join `0056_deploy_samples`. |
| `feat/parser-regression-tools` | Offline archived-email replay and parser regression generation | Depends on the sanitized fixture contract. No separate schema change in this branch. |
| `feat/tablecheck-reservations` | TableCheck restaurant confirmations as booked planner items | Uses a native reader and existing planner items. It does not depend on KDE or add a schema migration. |
| `feat/trip-banner-images` | Upload covers, search Unsplash, and save selected images locally with attribution | Adds `trips.image_credit`. The deployment lineage uses `0059_trip_image_credit`. Do not replay an older migration that adds the same column. |
| `fix/overnight-flight-dates` | Overnight flight date and stay-gap corrections | Depends on airport-local date handling and stay coverage. No schema migration. |
| `fix/visited-countries-year-test` | Pin a completed train journey to a fixed year so the year filter test also passes on January 1 | Test-only fix based on `main` at commit `184c163`. No schema change. |

The calendar branch is the base of several local deploy changes. The integration history also contains email AI, diagnostics, parser samples, structured booking review, Marriott, trip covers, TableCheck, EasyJet, and overnight flight fixes. Keep dependencies in their existing merge ancestry when reconciling upstream changes.

## Deploy-specific changes

The `deploy` line contains local deployment integrations that are not upstream product commits. These include the persistent calendar subscription feature and migration joins, proxy authentication and identity binding, deployment AI credential compatibility, email diagnostics, opt-in email AI, structured mixed flight and stay review, private parser sample archive and approval, Unsplash search with local cover storage and attribution, deploy-focused migration tests, and the GHCR release workflow. The EasyJet, diagnostics, and Unsplash branch tips are not ancestors of integration. Their changes were adapted into the deployment line. Use `git cherry` and file diffs to identify what was adapted before merging or cherry-picking historical patches.

The integration CI workflow is `.github/workflows/pr.yml`. It runs on pushes and pull requests targeting `main` or `integration`. The deploy workflow is `.github/workflows/build.yml`. It validates the exact integration CI run before publishing and checks that the deploy SHA is still the current deploy tip. A successful deploy build publishes the full SHA image tag, `latest`, and the existing `calendar-subscriptions` tag to GHCR.

`scripts/promote.sh FULL_SHA` requires a full 40-character SHA. It fetches remote integration and deploy, requires the SHA to be the remote integration tip and a descendant of deploy, checks the latest matching successful push run on integration through `scripts/check-integration-ci.sh`, then pushes that SHA to deploy. It does not change local branches. The check script needs `gh`, `jq`, and GitHub API authentication through `gh auth` or `GH_TOKEN`.

The upstream `main` workflow still has tag and manual image publishing paths. Do not create `v*` tags or manually dispatch an image build from `main` for a deploy release. Promote through `integration` so the exact CI and deploy checks run.

## Change and release steps

1. Fetch both remotes and inspect the graph and status. Keep `main` aligned with upstream. Make upstream PRs from `feat/*` or `fix/*` based on `main`.
2. Make local deployment work from `fork/*` based on `integration`. Before merging, review the complete diff against its base and resolve migration dependencies.
3. Merge completed branches into `integration` with merge commits. Do not commit directly to `deploy`, force-push either release branch, or replace existing merge ancestry with a squash.
4. Wait for the push CI on the exact integration tip. Promote that full SHA with `scripts/promote.sh FULL_SHA`.
5. Confirm the deploy workflow validates the integration run and publishes the image for that SHA. Deploy the matching `sha-<fullsha>` image when pinning a release.

Upstream sync starts by fetching `upstream` and fast-forwarding mirror `main` with upstream history. Rebase or recreate only unmerged upstream feature branches when needed. For local work, merge the updated upstream `main` into `integration` and resolve conflicts there. Retire a patch only after its upstream equivalent is an ancestor of integration or the local diff is otherwise accounted for. Then delete the obsolete branch after checking it has no unique commits.

PRs [#70](https://github.com/thiagodsti/partiu/pull/70), [#71](https://github.com/thiagodsti/partiu/pull/71), and [#72](https://github.com/thiagodsti/partiu/pull/72) are open upstream PRs against `thiagodsti/partiu` `main`. PR #70 adds persistent iCalendar subscriptions, PR #71 adds Italian and forwarded English EasyJet parsing, and PR #72 fixes airport-local flight dates and overnight stay gaps. The corresponding feature and fix branches are listed above. PR #70 follow-up fixes are already recorded in integration history. Before considering a cherry-pick from any of these PRs, inspect the PR commits and run `git merge-base --is-ancestor <commit> integration`. Do not cherry-pick a commit already reachable from integration. Preserve original merge ancestry wherever it already exists.

After pushing `integration`, run these commands from its checkout. Review the commit and use the run ID for that SHA. If the run has not appeared yet, repeat the list command.

```bash
git fetch origin
sha=$(git rev-parse origin/integration)
git show --stat "$sha"
gh run list -R gbagnoli/partiu -w pr.yml -b integration -e push --commit "$sha"
```

Once approved for release, replace `RUN_ID` with that run's number. The script rechecks the SHA and CI result before pushing.

```bash
gh run watch RUN_ID -R gbagnoli/partiu --exit-status && scripts/promote.sh "$sha"
git ls-remote origin refs/heads/deploy
gh run list -R gbagnoli/partiu -w build.yml -b deploy --commit "$sha"
```

## Migration safety

Before merging schema work, inspect all Alembic heads and the deployed revision. The intended current graph has one head, `0059_trip_image_credit`, which is currently deployed. CI checks a fresh database and upgrade paths from both `0058_deploy_usage` and `0059_trip_image_credit`. When a future schema change advances the deployed revision, update `LAST_DEPLOYED_REVISION` in `backend/tests/test_fork_migrations.py` and keep both upgrade paths covered.

Migration numbering alone does not establish identity. Several revisions share the `0053` prefix. Preserve the existing revision IDs and merge points. Do not renumber migrations already deployed.

Trip image attribution is a specific trap. An earlier historical migration called `0053_trip_image_credit` and the deployment migration `0059_trip_image_credit` both add `trips.image_credit`. The deployment chain already ends with `0059_trip_image_credit`. Never apply both versions. If a database reports the column already exists, inspect its Alembic revision and schema before changing migration code. Do not mark a migration as applied by hand or drop the column to force an upgrade.

For a migration change, test a fresh SQLite database and copies at `0058_deploy_usage` and `0059_trip_image_credit`, then upgrade each to head and confirm the single head and resulting schema. Keep a backup before upgrading a real deployment. If a release fails before the migration runs, redeploy the previous image. If a migration has run, first determine whether it is reversible and whether writes have used the new schema. Restore a tested database backup with the matching previous image when rollback cannot safely reverse the migration. Do not downgrade production by guesswork.

## Recovery

If promotion fails, read the reported SHA, remote integration tip, deploy tip, and workflow conclusion. Fix or rerun CI by making a new integration commit or waiting for the correct run, then promote the new exact tip. Do not force-push deploy to work around an ancestry or CI rejection.

If deploy publishing fails, keep deploy at its current fast-forward tip and inspect the build run. The workflow rejects stale deploy commits so an older job cannot overwrite image tags after a newer promotion. Retry only after confirming the deploy tip and integration CI identity.

If upstream has merged a PR while its local branch remains, check ancestry before replaying it. Existing merge commits are the record of integration. Remove an obsolete patch through a reviewed follow-up change when necessary, not by rewriting deploy history.
