"""Keep the pull request workflow free of anything that could reach a tenant."""

import re

import pytest
import yaml

PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def workflows(root):
    files = sorted((root / ".github/workflows").glob("*.y*ml"))
    assert files
    return {f.name: yaml.safe_load(f.read_text(encoding="utf-8")) for f in files}


def test_shared_setup_is_pinned_too(root):
    action = yaml.safe_load((root / ".github/actions/setup/action.yml").read_text(encoding="utf-8"))
    used = [step["uses"] for step in action["runs"]["steps"] if "uses" in step]
    assert used and all(PINNED.match(a) for a in used)


def test_releases_wait_their_turn_and_verify_always_runs(root):
    for name, job in workflows(root)["release.yml"]["jobs"].items():
        wanted = {"group": f"entra-{name}", "cancel-in-progress": False, "queue": "max"}
        assert job["concurrency"] == wanted
        assert job["with"]["environment"] == name
        # Only Dev's checks can be made to fail on purpose, and only from a manual start.
        drill = {"fail_checks": "${{ inputs.fail_dev_checks == true }}"} if name == "dev" else {}
        assert job["with"] == {"environment": name, **drill}
    jobs = workflows(root)["deploy-environment.yml"]["jobs"]
    assert jobs["verify"]["if"] == "always()"
    assert set(jobs["verify"]["needs"]) == set(jobs) - {"verify", "app-checks"}
    # Only the jobs that deploy, grant, change policies, and change agents may use an identity
    # that can write.
    writers = {
        n: j["environment"]
        for n, j in jobs.items()
        if "environment" in j and not j["environment"].endswith("-read")
    }
    assert writers == {
        "deploy": "${{ inputs.environment }}",
        "consent": "${{ inputs.environment }}-consent",
        "policy": "${{ inputs.environment }}-policy",
        "agent": "${{ inputs.environment }}-agent",
    }


def test_grants_follow_deploy_and_run_only_when_planned(root):
    jobs = workflows(root)["deploy-environment.yml"]["jobs"]
    consent = jobs["consent"]
    # From Phase 10, after the agent job too, which can make the agent identity it gives a role.
    assert consent["needs"] == ["plan", "deploy", "agent"]
    assert "needs.plan.outputs.consent_changes == 'true'" in consent["if"]
    assert "!contains(needs.*.result, 'failure')" in consent["if"]
    verify = jobs["verify"]["steps"][-1]["env"]
    assert verify["CONSENT_RESULT"] == "${{ needs.consent.result }}"


def test_policies_follow_deploy_and_change_only_when_planned(root):
    jobs = workflows(root)["deploy-environment.yml"]["jobs"]
    policy = jobs["policy"]
    assert policy["needs"] == ["plan", "deploy"]
    assert "needs.plan.outputs.policy_changes == 'true'" in policy["if"]
    assert "!contains(needs.*.result, 'failure')" in policy["if"]
    verify = jobs["verify"]["steps"][-1]["env"]
    assert verify["POLICY_RESULT"] == "${{ needs.policy.result }}"


def test_application_checks_cannot_sign_in_and_decide_the_release(root):
    workflow = workflows(root)["deploy-environment.yml"]
    checks = workflow["jobs"]["app-checks"]
    assert checks["permissions"] == {"contents": "read"}
    assert "environment" not in checks
    assert checks["needs"] == "verify"
    assert checks["if"] == "!cancelled() && needs.verify.outputs.verified == 'true'"
    # A release moves on only when this job says so.
    verified = workflow[True]["workflow_call"]["outputs"]["verified"]["value"]
    assert verified == "${{ jobs.app-checks.outputs.verified }}"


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
                assert "environment" in job or "uses" in job, name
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


def test_the_sample_image_is_built_from_main_only_and_cannot_sign_in(root):
    workflow = workflows(root)["sample-image.yml"]
    assert workflow[True] == {
        "push": {"branches": ["main"], "paths": ["samples/service-desk/**"]},
        "workflow_dispatch": None,
    }
    assert workflow["permissions"] == {}
    [job] = workflow["jobs"].values()
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    assert "environment" not in job


def test_agents_follow_deploy_and_change_only_when_planned(root):
    jobs = workflows(root)["deploy-environment.yml"]["jobs"]
    agent = jobs["agent"]
    assert agent["needs"] == ["plan", "deploy"]
    assert "needs.plan.outputs.agent_changes == 'true'" in agent["if"]
    assert "!contains(needs.*.result, 'failure')" in agent["if"]
    verify = jobs["verify"]["steps"][-1]["env"]
    assert verify["AGENT_RESULT"] == "${{ needs.agent.result }}"


def test_no_job_is_skipped_just_because_an_earlier_one_was(root):
    """GitHub skips a job when any job before it was skipped, unless its condition checks the
    run's status itself. Deploy and consent are skipped whenever there is nothing to change, so
    every job after them must say what it waits for."""
    jobs = workflows(root)["deploy-environment.yml"]["jobs"]

    def needs(name):
        found = jobs[name].get("needs", [])
        return [found] if isinstance(found, str) else found

    def before(name):
        found = set(needs(name))
        for earlier in needs(name):
            found |= before(earlier)
        return found

    skippable = {n for n, job in jobs.items() if "if" in job and "always()" not in job["if"]}
    for name, job in jobs.items():
        if before(name) & skippable:
            condition = job.get("if", "")
            assert "always()" in condition or "!cancelled()" in condition, name


def test_the_drift_scan_runs_by_hand_waits_for_releases_and_cannot_change_a_tenant(root):
    found = workflows(root)
    scan, release = found["drift.yml"], found["release.yml"]
    # Until Phase 8's tenant work starts, nothing starts it but a person.
    assert scan[True] == {"workflow_dispatch": None}
    for name in ("dev", "test", "prod"):
        assert scan["jobs"][name]["concurrency"] == release["jobs"][name]["concurrency"]
    jobs = found["drift-environment.yml"]["jobs"]
    assert jobs["scan"]["environment"] == "${{ inputs.environment }}-read"
    assert jobs["scan"]["permissions"] == {"contents": "read", "id-token": "write"}
    # The job that writes issues cannot sign in, and never runs for another branch.
    assert jobs["issues"]["permissions"] == {
        "contents": "read",
        "issues": "write",
        "actions": "write",
    }
    assert "environment" not in jobs["issues"]
    assert jobs["issues"]["if"] == "!cancelled() && github.ref == 'refs/heads/main'"
