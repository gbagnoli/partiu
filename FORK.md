# Fork and release runbook

## Branch model

`main` is a pristine mirror of upstream `main`. Keep it aligned with upstream. Make upstream contributions on `feat/*` or `fix/*` branches created from `main`. Do not add local deployment changes to `main`.

`integration` is the release staging line. It was created from deploy commit `776d6ce` and retains deploy ancestry. Create local-only changes as `fork/*` from `integration`. Merge completed work into `integration` with merge commits so the original branch ancestry stays visible. Do not squash away that history. Upstream feature branches do not carry this file by design.

Keep the inventory below current as branches land, are replaced, or are retired. Verify a branch's actual diff and ancestry before using this table as an implementation checklist.

## Current feature and fix branches

| Branch | Scope | Dependencies and migration notes |
| --- | --- | --- |
| `feat/booking-email-review` | Submit missed or partial booking email for consent-gated AI review, inspect structured flight and stay reservations, and choose what to import | Depends on structured booking review and its email AI setup. Migration lineage includes `0054_booking_review`. |
| `feat/calendar-subscriptions` | Persistent calendar feeds with HTTPS and Webcal copy controls, guarded regeneration and revocation, configurable banners, timezone-aware planner events and revision tracking for synced and shared flights | Depends on calendar and received-email history. It adds `0051_calendar`. New subscriptions default to the trip banner and timed stays; optional `stay_banners` adds an all-day stay span, and stays without a clock get date-only endpoint markers. Planner timezone inference uses valid item coordinates, then same-trip day stops or a covering stay, leaving conflicting or unknown zones floating. Deploy-only `0054_merge_email` joins diagnostics revision `0053_email` with the calendar and received-email history at `0053_merge`. Deploy-specific AI joins later at `0055_deploy_ai`, followed by further deployment joins through `0058_deploy_usage`. |
| `feat/easyjet-parser` | EasyJet Europe confirmation parsing and mixed-operator leg separation | Parser-only work. No schema migration. |
| `feat/email-ai-provider` | Email AI retry cycles and atomic quota reservations | Depends on opt-in email AI settings and usage. Review migration ancestry including `0053_email_ai`, `0053_ai_usage`, and deployment joins. |
| `feat/email-diagnostics` | Received-email processing details, filtering and extraction trace outcomes, expandable UI details, and an optional private rotating JSONL log | Depends on received-email metadata and parser pipeline. It adds revision `0053_email` and deploy-only merge `0054_merge_email`. |
| `feat/marriott-stays` | Marriott hotel confirmations, forwarded plain-text alternatives, and separate reporting for new and existing stays with trip links | Uses the shared stay and expense importers. Parser version 46 on integration triggers a rescan. No schema change. |
| `feat/opentable-ticketweb` | Import confirmed OpenTable reservations and TicketWeb concerts as booked items on an existing trip | Builds on `feat/tablecheck-reservations`. Parser version 47 on integration triggers a mailbox rescan. No schema change. |
| `feat/parser-fixtures` | Parser sample approval safeguards and archive race fix | Depends on the private sanitized parser sample archive and retention. Samples are opt-in, and only approved examples can be exported. Review `0053_parser_samples` and the deployment join `0056_deploy_samples`. |
| `feat/parser-regression-tools` | Offline archived-email replay and parser regression generation | Depends on the sanitized fixture contract. No separate schema change in this branch. |
| `feat/tablecheck-reservations` | TableCheck restaurant confirmations as booked planner items | Uses a native reader and existing planner items. It does not depend on KDE or add a schema migration. |
| `feat/trip-banner-images` | Upload covers, search Unsplash, and save selected images locally with attribution | Adds `trips.image_credit`. The deployment lineage uses `0059_trip_image_credit`. Do not replay an older migration that adds the same column. |
| `fix/overnight-flight-dates` | Overnight flight date and stay-gap corrections | Depends on airport-local date handling and stay coverage. No schema migration. |
| `fix/visited-countries-year-test` | Pin a completed train journey to a fixed year so the year filter test also passes on January 1 | Test-only fix based on `main` at commit `184c163`. No schema change. |

## Current fork maintenance branch

| Branch | Scope | Dependencies and migration notes |
| --- | --- | --- |
| `fork/auto-promote` | Automatically promote the current integration tip after successful CI and publish its Docker image | Fork-only release automation. No schema change. Keep `main` as the upstream mirror. |

The calendar branch is the base of several local deploy changes. The integration history also contains email AI, diagnostics, parser samples, structured booking review, Marriott, trip covers, TableCheck, EasyJet, and overnight flight fixes. Keep dependencies in their existing merge ancestry when reconciling upstream changes.

## Deploy-specific changes

The `deploy` line contains local deployment integrations that are not upstream product commits. These include the persistent calendar subscription feature and migration joins, proxy authentication and identity binding, deployment AI credential compatibility, email diagnostics, opt-in email AI, structured mixed flight and stay review, private parser sample archive and approval, Unsplash search with local cover storage and attribution, deploy-focused migration tests, and the GHCR release workflow. The EasyJet, diagnostics, and Unsplash branch tips are not ancestors of integration. Their changes were adapted into the deployment line. Use `git cherry` and file diffs to identify what was adapted before merging or cherry-picking historical patches.

The fork release automation lives in `.github/workflows/pr.yml`. A push to `integration` runs backend, frontend, Docker, and E2E checks. Automatic promotion depends on all four checks succeeding in that same still-running workflow, and only proceeds when its SHA remains the current integration tip. The job uses a plain fast-forward update of `deploy`, so it cannot discard deploy history. It then calls `.github/workflows/build.yml` as a reusable workflow. This explicit call is required because a `deploy` push made with `GITHUB_TOKEN` does not start another push workflow. The reusable publisher also confirms its SHA is still the deploy tip before publishing `ghcr.io/gbagnoli/partiu:sha-<fullsha>`, `:latest`, and `:calendar-subscriptions`.

`scripts/promote.sh FULL_SHA` remains available for a manual recovery or release after successful CI. It requires a full 40-character SHA, fetches remote integration and deploy, requires the SHA to be the remote integration tip and a descendant of deploy, and checks the latest matching successful push run on integration through `scripts/check-integration-ci.sh` before pushing. That manual push starts the standalone `build.yml` push path, which validates completed CI with the same check script before publishing. The automatic path uses the four checks in its current workflow run and does not query for a completed run. The script does not change local branches. The check script needs `gh`, `jq`, and GitHub API authentication through `gh auth` or `GH_TOKEN`. Keep `main` as the pristine upstream mirror. The workflow needs no new PAT or other secret.

Do not create `v*` tags or manually dispatch an image build from `main` for a deploy release. Release from `integration` so the exact CI and deploy checks run.

## Change and release steps

1. Fetch both remotes and inspect the graph and status. Keep `main` aligned with upstream. Make upstream PRs from `feat/*` or `fix/*` based on `main`.
2. Make local deployment work from `fork/*` based on `integration`. Before merging, review the complete diff against its base and resolve migration dependencies.
3. Merge completed branches into `integration` with merge commits. Do not commit directly to `deploy`, force-push either release branch, or replace existing merge ancestry with a squash.
4. Watch the push CI for the exact integration tip. A successful run promotes that exact tip automatically with a fast-forward and calls the reusable image publisher.
5. Confirm the deploy update and publish job use the expected full SHA. Deploy `ghcr.io/gbagnoli/partiu:sha-<fullsha>` when pinning a release.

Upstream sync starts by fetching `upstream` and fast-forwarding mirror `main` with upstream history. Rebase or recreate only unmerged upstream feature branches when needed. For local work, merge the updated upstream `main` into `integration` and resolve conflicts there. Retire a patch only after its upstream equivalent is an ancestor of integration or the local diff is otherwise accounted for. Then delete the obsolete branch after checking it has no unique commits.

PRs [#70](https://github.com/thiagodsti/partiu/pull/70), [#71](https://github.com/thiagodsti/partiu/pull/71), and [#72](https://github.com/thiagodsti/partiu/pull/72) are upstream PRs against `thiagodsti/partiu` `main`. PR #70 adds persistent iCalendar subscriptions, PR #71 adds Italian and forwarded English EasyJet parsing, and PR #72 fixes airport-local flight dates and overnight stay gaps. The corresponding feature and fix branches are listed above. PR #70 follow-up fixes are already recorded in integration history. Before considering a cherry-pick from any of these PRs, inspect the PR commits and run `git merge-base --is-ancestor <commit> integration`. Do not cherry-pick a commit already reachable from integration. Preserve original merge ancestry wherever it already exists.

After pushing `integration`, run these commands from its checkout. Review the commit and follow the run for that SHA. If the run has not appeared yet, repeat the list command. The watcher reports the complete CI result. A successful run starts automatic promotion, followed by the reusable publish job.

```bash
git fetch origin
sha=$(git rev-parse origin/integration)
git show --stat "$sha"
gh run list -R gbagnoli/partiu -w pr.yml -b integration -e push --commit "$sha"
```

Watch the CI run to completion. Use the manual promotion path only when automatic promotion needs recovery and the exact current integration tip has a completed successful push run.

```bash
gh run watch RUN_ID -R gbagnoli/partiu --exit-status
git ls-remote origin refs/heads/deploy
gh run list -R gbagnoli/partiu -w pr.yml -b integration --commit "$sha"
```

The image publish job is part of the CI workflow run because it is called as a reusable workflow. Inspect that run's `promote` and `publish` jobs for the SHA. A separate `build.yml` push run is used only for the manual deploy push path.

## Migration safety

Before merging schema work, inspect all Alembic heads and the deployed revision. The intended current graph has one head, `0059_trip_image_credit`, which is currently deployed. CI checks a fresh database and upgrade paths from both `0058_deploy_usage` and `0059_trip_image_credit`. When a future schema change advances the deployed revision, update `LAST_DEPLOYED_REVISION` in `backend/tests/test_fork_migrations.py` and keep both upgrade paths covered.

Migration numbering alone does not establish identity. Several revisions share the `0053` prefix. Preserve the existing revision IDs and merge points. Do not renumber migrations already deployed.

Trip image attribution is a specific trap. An earlier historical migration called `0053_trip_image_credit` and the deployment migration `0059_trip_image_credit` both add `trips.image_credit`. The deployment chain already ends with `0059_trip_image_credit`. Never apply both versions. If a database reports the column already exists, inspect its Alembic revision and schema before changing migration code. Do not mark a migration as applied by hand or drop the column to force an upgrade.

For a migration change, test a fresh SQLite database and copies at `0058_deploy_usage` and `0059_trip_image_credit`, then upgrade each to head and confirm the single head and resulting schema. Keep a backup before upgrading a real deployment. If a release fails before the migration runs, redeploy the previous image. If a migration has run, first determine whether it is reversible and whether writes have used the new schema. Restore a tested database backup with the matching previous image when rollback cannot safely reverse the migration. Do not downgrade production by guesswork.

## Recovery

If automatic promotion fails or is skipped, read the reported SHA, remote integration tip, deploy tip, and job conclusion. If integration moved, wait for the successful CI run for its new exact tip. If the same tip still has successful CI and the promotion job failed transiently, rerun the failed job or workflow and check that `deploy` still has the expected parent first. The manual `scripts/promote.sh FULL_SHA` path rechecks the current tip, ancestry, and successful CI before pushing. Do not force-push deploy to work around an ancestry or CI rejection.

If image publishing fails, keep deploy at its current fast-forward tip and inspect the publish job in the CI run. The workflow rejects stale deploy commits so an older job cannot overwrite the `sha-<fullsha>`, `latest`, or `calendar-subscriptions` tags after a newer promotion. Retry only after confirming the deploy tip and integration CI identity. The publisher does not create version tags.

If upstream has merged a PR while its local branch remains, check ancestry before replaying it. Existing merge commits are the record of integration. Remove an obsolete patch through a reviewed follow-up change when necessary, not by rewriting deploy history.
