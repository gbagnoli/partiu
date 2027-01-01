"""Offline checks for the guarded integration-to-deploy promotion scripts."""

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROMOTE = ROOT / "scripts" / "promote.sh"
VERIFY = ROOT / "scripts" / "check-integration-ci.sh"
SHA = "a" * 40
DEPLOY = "b" * 40
OTHER = "c" * 40


def _bin(tmp_path: Path, name: str, body: str) -> None:
    executable = tmp_path / "bin" / name
    executable.parent.mkdir(exist_ok=True)
    executable.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body)
    executable.chmod(0o755)


def _run(script: Path, tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PATH"] = f"{tmp_path / 'bin'}:{env['PATH']}"
    return subprocess.run(
        [str(script), *args], cwd=tmp_path, env=env, text=True, capture_output=True, check=False
    )


def _record(sha: str = SHA, **updates: str) -> dict[str, str]:
    run = {
        "head_sha": sha,
        "head_branch": "integration",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
    }
    run.update(updates)
    return run


class TestCheckIntegrationCi:
    def test_requires_full_sha(self, tmp_path: Path):
        _bin(tmp_path, "gh", "exit 99\n")
        result = _run(VERIFY, tmp_path, "abc")
        assert result.returncode == 2
        assert "full 40-character" in result.stderr

    def test_accepts_successful_exact_push_run(self, tmp_path: Path):
        payload = json.dumps({"workflow_runs": [_record()]})
        _bin(tmp_path, "gh", f"printf '%s' '{payload}'\n")
        result = _run(VERIFY, tmp_path, SHA)
        assert result.returncode == 0, result.stderr
        assert "CI passed" in result.stdout

    def test_rejects_missing_pending_failed_pr_wrong_branch_and_other_sha(self, tmp_path: Path):
        cases = [
            ({"workflow_runs": []}, "no CI run"),
            ({"workflow_runs": [_record(status="in_progress", conclusion="")]}, "completed/success"),
            ({"workflow_runs": [_record(conclusion="failure")]}, "completed/success"),
            ({"workflow_runs": [_record(event="pull_request")]}, "not a push"),
            ({"workflow_runs": [_record(head_branch="deploy")]}, "not a push"),
            ({"workflow_runs": [_record(sha="c" * 40)]}, "no CI run"),
        ]
        for payload, expected in cases:
            _bin(tmp_path, "gh", f"printf '%s' '{json.dumps(payload)}'\n")
            result = _run(VERIFY, tmp_path, SHA)
            assert result.returncode != 0
            assert expected in result.stderr


class TestPromote:
    def test_checks_then_pushes_sha_without_checkout(self, tmp_path: Path):
        calls = tmp_path / "calls"
        _bin(
            tmp_path,
            "git",
            f"""printf '%s\\n' "$*" >> '{calls}'
case "$*" in
  "remote get-url origin") printf '%s\\n' 'git@github.com:gbagnoli/partiu.git' ;;
  "remote get-url --push --all origin") printf '%s\\n' 'git@github.com:gbagnoli/partiu.git' ;;
  "rev-parse refs/remotes/origin/integration") printf '%s\\n' '{SHA}' ;;
  "rev-parse refs/remotes/origin/deploy") printf '%s\\n' '{DEPLOY}' ;;
  "merge-base --is-ancestor {DEPLOY} {SHA}") exit 0 ;;
  "fetch origin "*) ;;
  "push origin {SHA}:refs/heads/deploy") ;;
  *) echo "unexpected git invocation: $*" >&2; exit 90 ;;
esac
""",
        )
        payload = json.dumps({"workflow_runs": [_record()]})
        _bin(tmp_path, "gh", f"printf '%s' '{payload}'\n")
        result = _run(PROMOTE, tmp_path, SHA)
        assert result.returncode == 0, result.stderr
        invocations = calls.read_text().splitlines()
        assert any(command.startswith("fetch origin ") for command in invocations)
        assert invocations[-1] == f"push origin {SHA}:refs/heads/deploy"
        assert not any(command.startswith(("checkout", "switch")) for command in invocations)

    def test_refuses_stale_tip_and_non_descendant_without_push(self, tmp_path: Path):
        calls = tmp_path / "calls"
        _bin(
            tmp_path,
            "git",
            f"""printf '%s\\n' "$*" >> '{calls}'
case "$*" in
  "remote get-url origin"|"remote get-url --push --all origin") printf '%s\\n' 'https://github.com/gbagnoli/partiu.git' ;;
  "rev-parse refs/remotes/origin/integration") printf '%s\\n' '{OTHER}' ;;
  "rev-parse refs/remotes/origin/deploy") printf '%s\\n' '{DEPLOY}' ;;
  "merge-base --is-ancestor {DEPLOY} {SHA}") exit 1 ;;
  "fetch origin "*) ;;
  "push origin "*) exit 92 ;;
  *) exit 90 ;;
esac
""",
        )
        stale = _run(PROMOTE, tmp_path, SHA)
        assert stale.returncode != 0
        assert "not the remote integration tip" in stale.stderr
        assert not any(line.startswith("push origin") for line in calls.read_text().splitlines())

    def test_refuses_non_descendant_without_push(self, tmp_path: Path):
        calls = tmp_path / "calls"
        _bin(
            tmp_path,
            "git",
            f"""printf '%s\\n' "$*" >> '{calls}'
case "$*" in
  "remote get-url origin"|"remote get-url --push --all origin") printf '%s\\n' 'https://github.com/gbagnoli/partiu.git' ;;
  "rev-parse refs/remotes/origin/integration") printf '%s\\n' '{SHA}' ;;
  "rev-parse refs/remotes/origin/deploy") printf '%s\\n' '{DEPLOY}' ;;
  "merge-base --is-ancestor {DEPLOY} {SHA}") exit 1 ;;
  "fetch origin "*) ;;
  "push origin "*) exit 92 ;;
  *) exit 90 ;;
esac
""",
        )
        _bin(tmp_path, "gh", "exit 99\n")
        result = _run(PROMOTE, tmp_path, SHA)
        assert result.returncode != 0
        assert "not a descendant" in result.stderr
        assert not any(line.startswith("push origin") for line in calls.read_text().splitlines())

    def test_refuses_failed_ci_without_push(self, tmp_path: Path):
        calls = tmp_path / "calls"
        _bin(
            tmp_path,
            "git",
            f"""printf '%s\\n' "$*" >> '{calls}'
case "$*" in
  "remote get-url origin"|"remote get-url --push --all origin") printf '%s\\n' 'https://github.com/gbagnoli/partiu.git' ;;
  "rev-parse refs/remotes/origin/integration") printf '%s\\n' '{SHA}' ;;
  "rev-parse refs/remotes/origin/deploy") printf '%s\\n' '{DEPLOY}' ;;
  "merge-base --is-ancestor {DEPLOY} {SHA}") exit 0 ;;
  "fetch origin "*) ;;
  "push origin "*) exit 92 ;;
  *) exit 90 ;;
esac
""",
        )
        _bin(tmp_path, "gh", f"printf '%s' '{json.dumps({'workflow_runs': [_record(conclusion='failure')]})}'\n")
        result = _run(PROMOTE, tmp_path, SHA)
        assert result.returncode != 0
        assert "completed/success" in result.stderr
        assert not any(line.startswith("push origin") for line in calls.read_text().splitlines())

    def test_rejects_wrong_origin_before_fetch(self, tmp_path: Path):
        calls = tmp_path / "calls"
        _bin(
            tmp_path,
            "git",
            f"""printf '%s\\n' "$*" >> '{calls}'
case "$*" in
  "remote get-url origin") printf '%s\\n' 'https://github.com/elsewhere/partiu.git' ;;
  *) exit 91 ;;
esac
""",
        )
        result = _run(PROMOTE, tmp_path, SHA)
        assert result.returncode != 0
        assert "origin must point" in result.stderr
        assert calls.read_text().splitlines() == ["remote get-url origin"]

    def test_rejects_non_full_sha(self, tmp_path: Path):
        result = _run(PROMOTE, tmp_path, "1234")
        assert result.returncode == 2
