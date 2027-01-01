#!/usr/bin/env bash
set -euo pipefail

REPOSITORY="gbagnoli/partiu"
WORKFLOW="pr.yml"
BRANCH="integration"
SHA="${1:-}"

if [[ ! "${SHA}" =~ ^[0-9a-fA-F]{40}$ ]]; then
  echo "check-integration-ci: expected a full 40-character commit SHA" >&2
  exit 2
fi

if ! command -v gh >/dev/null 2>&1 || ! command -v jq >/dev/null 2>&1; then
  echo "check-integration-ci: gh and jq are required" >&2
  exit 2
fi

RUNS="$(gh api "repos/${REPOSITORY}/actions/workflows/${WORKFLOW}/runs?branch=${BRANCH}&event=push&head_sha=${SHA,,}&per_page=100")" || {
  echo "check-integration-ci: unable to read workflow runs (authenticate with GH_TOKEN or gh auth)" >&2
  exit 1
}

# The workflow-run endpoint is newest first. Select the newest run for this
# exact commit, then check every identity field instead of trusting query filters.
RUN="$(jq -c --arg sha "${SHA,,}" '[.workflow_runs[] | select((.head_sha | ascii_downcase) == $sha)] | first // empty' <<<"${RUNS}")"
if [[ -z "${RUN}" ]]; then
  echo "check-integration-ci: no CI run found for ${SHA} on ${BRANCH}" >&2
  exit 1
fi

EVENT="$(jq -r '.event // ""' <<<"${RUN}")"
HEAD_BRANCH="$(jq -r '.head_branch // ""' <<<"${RUN}")"
HEAD_SHA="$(jq -r '.head_sha // ""' <<<"${RUN}" | tr '[:upper:]' '[:lower:]')"
CONCLUSION="$(jq -r '.conclusion // ""' <<<"${RUN}")"
STATUS="$(jq -r '.status // ""' <<<"${RUN}")"

if [[ "${EVENT}" != "push" || "${HEAD_BRANCH}" != "${BRANCH}" || "${HEAD_SHA}" != "${SHA,,}" ]]; then
  echo "check-integration-ci: latest matching run is not a push for ${SHA} on ${BRANCH}" >&2
  exit 1
fi
if [[ "${STATUS}" != "completed" || "${CONCLUSION}" != "success" ]]; then
  echo "check-integration-ci: CI for ${SHA} is '${STATUS:-unknown}/${CONCLUSION:-pending}', expected completed/success" >&2
  exit 1
fi

echo "check-integration-ci: CI passed for ${SHA} on ${BRANCH}"
