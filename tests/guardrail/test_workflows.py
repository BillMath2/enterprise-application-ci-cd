"""Keep the pull request workflow free of anything that could reach a tenant."""

import re

import pytest
import yaml

PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def workflows(root):
    files = sorted((root / ".github/workflows").glob("*.y*ml"))
    assert files
    return {f.name: yaml.safe_load(f.read_text(encoding="utf-8")) for f in files}


def test_actions_are_pinned_to_a_commit(root):
    for name, workflow in workflows(root).items():
        for job in workflow["jobs"].values():
            used = [job["uses"]] if "uses" in job else []
            used += [step["uses"] for step in job.get("steps", []) if "uses" in step]
            for action in used:
                assert action.startswith("./") or PINNED.match(action), f"{name}: {action}"


def test_no_workflow_runs_untrusted_code_with_trust(root):
    for name, workflow in workflows(root).items():
        # YAML reads the key "on" as true.
        assert "pull_request_target" not in (workflow.get("on") or workflow[True]), name


def test_jobs_that_sign_in_use_a_github_environment_and_never_run_for_pull_requests(root):
    found = 0
    for name, workflow in workflows(root).items():
        assert "id-token" not in (workflow.get("permissions") or {}), f"{name}: grant it per job"
        for job in workflow["jobs"].values():
            if "id-token" in (job.get("permissions") or {}):
                found += 1
                assert "environment" in job, name
                assert "pull_request" not in workflow[True], name
    assert found


@pytest.fixture
def ci(root):
    return workflows(root)["ci.yml"]


def test_ci_cannot_sign_in(root, ci):
    assert ci["permissions"] == {"contents": "read"}
    for job in ci["jobs"].values():
        assert set((job.get("permissions") or {}).values()) <= {"read", "none"}
        assert "environment" not in job
    text = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "secrets." not in text


def test_ci_has_no_path_filters(ci):
    for trigger in ci[True].values():
        assert not {"paths", "paths-ignore"} & set(trigger or {})


def test_required_check_covers_every_job_and_always_runs(ci):
    final = ci["jobs"]["ci"]
    assert final["if"] == "always()"
    assert set(final["needs"]) == set(ci["jobs"]) - {"ci"}
    assert all("if" not in job for name, job in ci["jobs"].items() if name != "ci")
