"""Offline checks for the guarded integration-to-deploy promotion scripts."""

import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROMOTE = ROOT / "scripts" / "promote.sh"
VERIFY = ROOT / "scripts" / "check-integration-ci.sh"
PR_WORKFLOW = ROOT / ".github" / "workflows" / "pr.yml"
BUILD_WORKFLOW = ROOT / ".github" / "workflows" / "build.yml"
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


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, check=True
    )
    return result.stdout.strip()


def _release_repo(tmp_path: Path) -> tuple[Path, str]:
    bare = tmp_path / "remote.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    subprocess.run(["git", "init", "-b", "integration", str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Release test")
    _git(work, "config", "user.email", "release-test@example.invalid")
    _git(work, "remote", "add", "origin", str(bare))

    (work / "history").write_text("base\n")
    _git(work, "add", "history")
    _git(work, "commit", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    _git(work, "branch", "deploy", base)
    (work / "history").write_text("integration\n")
    _git(work, "commit", "-am", "integration")
    integration_commit = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "origin", "integration", "deploy")
    return work, integration_commit


def _run_automatic_promotion(work: Path, tmp_path: Path, sha: str) -> subprocess.CompletedProcess[str]:
    workflow = yaml.load(PR_WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    step = next(
        step
        for step in workflow["jobs"]["promote"]["steps"]
        if step.get("id") == "promote"
    )
    output = tmp_path / "github-output"
    env = os.environ.copy()
    env.update({"GITHUB_SHA": sha, "GITHUB_OUTPUT": str(output)})
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=work,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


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
        assert not any("--force" in command for command in invocations)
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


class TestAutomaticPromotion:
    def test_promotes_integration_tip_and_sets_publish_output(self, tmp_path: Path):
        work, integration = _release_repo(tmp_path)

        result = _run_automatic_promotion(work, tmp_path, integration)

        assert result.returncode == 0, result.stderr
        assert _git(work, "ls-remote", "origin", "refs/heads/deploy").split()[0] == integration
        assert (tmp_path / "github-output").read_text() == "publish=true\n"

    def test_skips_stale_integration_sha_without_publishing(self, tmp_path: Path):
        work, integration = _release_repo(tmp_path)
        (work / "history").write_text("new integration tip\n")
        _git(work, "commit", "-am", "new integration tip")
        _git(work, "push", "origin", "integration")

        result = _run_automatic_promotion(work, tmp_path, integration)

        assert result.returncode == 0, result.stderr
        assert "Skipping stale release" in result.stdout
        assert _git(work, "ls-remote", "origin", "refs/heads/deploy").split()[0] != integration
        assert (tmp_path / "github-output").read_text() == "publish=false\n"

    def test_refuses_divergent_deploy_history_without_publishing(self, tmp_path: Path):
        work, integration = _release_repo(tmp_path)
        _git(work, "checkout", "deploy")
        (work / "deploy-only").write_text("divergent deploy\n")
        _git(work, "add", "deploy-only")
        _git(work, "commit", "-m", "divergent deploy")
        _git(work, "push", "origin", "deploy")

        result = _run_automatic_promotion(work, tmp_path, integration)

        assert result.returncode != 0
        assert "not its ancestor" in result.stderr
        assert _git(work, "ls-remote", "origin", "refs/heads/deploy").split()[0] != integration
        assert not (tmp_path / "github-output").exists()

    def test_rerun_when_deploy_already_at_tip_sets_publish_output(self, tmp_path: Path):
        work, integration = _release_repo(tmp_path)
        _git(work, "push", "origin", f"{integration}:refs/heads/deploy")

        result = _run_automatic_promotion(work, tmp_path, integration)

        assert result.returncode == 0, result.stderr
        assert "already deployed" in result.stdout
        assert (tmp_path / "github-output").read_text() == "publish=true\n"


class TestReleaseWorkflowGuards:
    def test_promote_requires_all_ci_and_only_runs_for_integration_push(self):
        workflow = yaml.load(PR_WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        promote = workflow["jobs"]["promote"]

        assert set(promote["needs"]) == {"backend", "frontend", "docker", "e2e"}
        assert "github.event_name == 'push'" in promote["if"]
        assert "github.repository == 'gbagnoli/partiu'" in promote["if"]
        assert "github.ref == 'refs/heads/integration'" in promote["if"]
        assert promote["permissions"]["contents"] == "write"

    def test_publish_calls_reusable_workflow_and_build_guards_deploy_and_tags(self):
        pr = yaml.load(PR_WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        publish = pr["jobs"]["publish"]
        assert publish["needs"] == ["promote"]
        assert publish["uses"] == "./.github/workflows/build.yml"
        assert publish["with"]["promoted"] == "true"
        assert "needs.promote.outputs.publish == 'true'" in publish["if"]

        build = yaml.load(BUILD_WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        steps = build["jobs"]["build-and-push"]["steps"]
        deploy_check = next(
            step for step in steps if step.get("name", "").startswith("Ensure this is still the deploy")
        )
        assert "refs/heads/deploy" in deploy_check["run"]
        metadata = next(step for step in steps if step.get("id") == "meta")
        tags = metadata["with"]["tags"].splitlines()
        assert tags == [
            "type=raw,value=calendar-subscriptions",
            "type=sha,format=long",
            "type=raw,value=latest",
        ]
        assert all("enable=" not in tag for tag in tags)
