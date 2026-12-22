import json
from datetime import UTC, datetime

import pytest

from entra_iac import drift, grants, repository
from entra_iac.bootstrap import Shell
from entra_iac.pipeline import Job, PipelineError

NOW = datetime(2026, 12, 22, 6, tzinfo=UTC)
REDIRECT = "https://attacker.example/callback"


def change(address, before, after, kind="azuread_application", actions=("update",)):
    """A change as plan_rules.changes keeps it."""
    return {
        "address": address,
        "type": kind,
        "actions": list(actions),
        "before": before,
        "after": after,
        "unknown": {},
        "importing": None,
    }


APP = 'module.application["{}"].azuread_application.this'
WEB = change(APP.format("service-desk"), {"web": [{"redirect_uris": [REDIRECT]}]}, {"web": [{}]})
DESCRIPTION = change(APP.format("saml-demo"), {"description": "x"}, {"description": "y"})
POLICY = change(
    'module.policy["require-mfa"].azuread_conditional_access_policy.this',
    {"state": "disabled"},
    {"state": "enabled"},
    kind="azuread_conditional_access_policy",
)


class FakeEvidence:
    def __init__(self):
        self.saved = {}

    def add(self, name, content):
        self.saved[name] = content


@pytest.fixture
def scan(root, tmp_path, monkeypatch):
    """Builds a scan of Dev whose parts answer as a test says, and runs it."""

    def build(plans=None, problems=(), changes=(), fail=None):
        repo, _ = repository.load(root)
        repo.applications["service-desk"]["technicalOwner"] = "service-desk-team"
        dev = repo.environments["dev"]
        evidence, called = FakeEvidence(), []
        plans = plans or {}

        def part(name, value):
            def answer(*args):
                called.append(name)
                if name == fail:
                    raise fail_with
                return value

            return answer

        fail_with = PipelineError("could not read from Microsoft Graph (HTTP 403)")
        monkeypatch.setattr(
            Job, "make_plan", lambda self: part(self.stack, plans.get(self.stack, []))()
        )
        monkeypatch.setattr(drift, "check_applications", part("applications", (problems, [], {})))
        monkeypatch.setattr(Job, "sign_on_changes", part("sign-on", []))
        monkeypatch.setattr(Job, "provisioning", part("provisioning", ([], [], {})))
        state = grants.State(None, {}, {}, list(changes))
        monkeypatch.setattr(Job, "grant_state", part("grants", state))
        monkeypatch.setattr(Job, "package_state", part("packages", None))
        monkeypatch.setattr(Job, "evidence", property(lambda self: evidence))
        env = {
            "AZURE_TENANT_ID": dev["tenantId"],
            "AZURE_CLIENT_ID": dev["clientIds"]["read"],
            "STATE_STORAGE_ACCOUNT": "account",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_RUN_ID": "7",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
        }
        monkeypatch.setattr(drift, "Job", lambda *a: Job(*a, Shell(), NOW))
        code = drift.run(root, repo, "dev", env)
        output = dict(x.split("=", 1) for x in (tmp_path / "output").read_text().splitlines())
        return code, output, evidence.saved["drift/7-1/dev.json"], called

    return build


def test_a_tenant_as_the_files_say_is_clean(scan, capsys):
    code, output, saved, _ = scan()
    assert code == 0
    assert output["result"] == "clean"
    assert json.loads(output["findings"]) == []
    assert json.loads(output["scanned"]) == list(drift.PARTS)
    assert saved["result"] == "clean"
    assert "no differences from the files" in capsys.readouterr().out


def test_each_difference_is_a_finding_with_its_severity_and_owner(scan, capsys):
    code, output, saved, _ = scan(
        plans={"deploy": [WEB, DESCRIPTION], "policy": [POLICY]},
        problems=[
            ("service-desk-scim", "has a secret or certificate"),
            ("saml-demo", "its enterprise application is not listed under Enterprise applications"),
        ],
        changes=[
            grants.change("service-desk", "revoke", "application", "Directory.ReadWrite.All"),
            grants.change("saml-demo", "grant", "delegated", "User.Read"),
        ],
    )
    # Drift is reported through the findings, so the scan itself succeeded.
    assert code == 0
    assert output["result"] == "drift"
    found = [(f["part"], f["subject"], f["severity"], f["owner"]) for f in saved["findings"]]
    assert found == [
        ("terraform", "service-desk", "critical", "service-desk-team"),
        ("terraform", "saml-demo", "low", "identity-team"),
        ("policies", "require-mfa", "critical", "identity-team"),
        ("applications", "service-desk-scim", "critical", "identity-team"),
        ("applications", "saml-demo", "low", "identity-team"),
        ("grants", "service-desk", "critical", "service-desk-team"),
        ("grants", "saml-demo", "low", "identity-team"),
    ]
    # Values go only to private evidence: the logs and the outputs name fields.
    public = capsys.readouterr().out + json.dumps(output)
    assert REDIRECT not in public
    assert "(web)" in public
    assert REDIRECT in json.dumps(saved["findings"])
    # The same difference keeps its ID from scan to scan, and has another in another tenant.
    web = drift.Finding("terraform", "service-desk", saved["findings"][0]["summary"], "", "")
    assert saved["findings"][0]["id"] == web.id("dev") != web.id("test")


def test_a_part_that_cannot_be_read_makes_the_scan_incomplete(scan, capsys):
    code, output, saved, called = scan(fail="grants")
    assert code == 1
    assert output["result"] == saved["result"] == "incomplete"
    assert "grants" not in json.loads(output["scanned"])
    assert saved["incomplete"] == {"grants": "could not read from Microsoft Graph (HTTP 403)"}
    # The rest is still read.
    assert "packages" in called
    assert "incomplete: grants" in capsys.readouterr().out


def test_without_the_deploy_stack_nothing_that_needs_it_is_read(scan):
    code, output, saved, called = scan(fail="deploy")
    assert code == 1
    assert sorted(saved["incomplete"]) == sorted(["terraform", *drift.NEEDS_TERRAFORM])
    assert not set(called) & drift.NEEDS_TERRAFORM
    assert json.loads(output["scanned"]) == ["policies", "grants"]
