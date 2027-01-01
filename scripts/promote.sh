#!/usr/bin/env bash
set -euo pipefail

REPOSITORY="gbagnoli/partiu"
SHA="${1:-}"

if [[ ! "${SHA}" =~ ^[0-9a-fA-F]{40}$ ]]; then
  echo "promote: expected a full 40-character commit SHA" >&2
  exit 2
fi
SHA="${SHA,,}"

ORIGIN="$(git remote get-url origin 2>/dev/null || true)"
case "${ORIGIN}" in
  'git@github.com:gbagnoli/partiu.git'|'https://github.com/gbagnoli/partiu.git'|'https://github.com/gbagnoli/partiu') ;;
  *) echo "promote: origin must point to github.com/${REPOSITORY}" >&2; exit 1 ;;
esac
PUSH_URLS="$(git remote get-url --push --all origin 2>/dev/null || true)"
if [[ -z "${PUSH_URLS}" ]]; then
  echo "promote: origin has no push URL" >&2
  exit 1
fi
while IFS= read -r PUSH_URL; do
  case "${PUSH_URL}" in
    'git@github.com:gbagnoli/partiu.git'|'https://github.com/gbagnoli/partiu.git'|'https://github.com/gbagnoli/partiu') ;;
    *) echo "promote: origin push URL must point to github.com/${REPOSITORY}" >&2; exit 1 ;;
  esac
done <<<"${PUSH_URLS}"

git fetch origin \
  refs/heads/integration:refs/remotes/origin/integration \
  refs/heads/deploy:refs/remotes/origin/deploy

INTEGRATION_TIP="$(git rev-parse refs/remotes/origin/integration)"
DEPLOY_TIP="$(git rev-parse refs/remotes/origin/deploy)"
if [[ "${SHA}" != "${INTEGRATION_TIP}" ]]; then
  echo "promote: ${SHA} is not the remote integration tip (${INTEGRATION_TIP})" >&2
  exit 1
fi
if ! git merge-base --is-ancestor "${DEPLOY_TIP}" "${SHA}"; then
  echo "promote: ${SHA} is not a descendant of remote deploy (${DEPLOY_TIP})" >&2
  exit 1
fi

"$(dirname "$0")/check-integration-ci.sh" "${SHA}"
git push origin "${SHA}:refs/heads/deploy"
