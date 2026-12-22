import json
import urllib.parse
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from entra_iac import drift, grants, packages, repository
from entra_iac.bootstrap import Shell
from entra_iac.pipeline import Job, PipelineError

NOW = datetime(2026, 12, 22, 6, tzinfo=UTC)
REDIRECT = "https://attacker.example/callback"
# The parts that need what the files say a tenant holds, and so are faked in the scan's tests.
OUTSIDE = ("outside-applications", "outside-policies", "pipeline-identities", "graph-grants")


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


def environment_values(dev, tmp_path):
    return {
        "AZURE_TENANT_ID": dev["tenantId"],
        "AZURE_CLIENT_ID": dev["clientIds"]["read"],
        "STATE_STORAGE_ACCOUNT": "account",
        "GITHUB_SHA": "a" * 40,
        "GITHUB_RUN_ID": "7",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }


@pytest.fixture
def scan(root, tmp_path, monkeypatch):
    """Builds a scan of Dev whose parts answer as a test says, and runs it."""

    def build(plans=None, problems=(), changes=(), fail=None, exceptions=()):
        repo, _ = repository.load(root)
        repo.applications["service-desk"]["technicalOwner"] = "service-desk-team"
        repo.policies["drift"]["exceptions"] = list(exceptions)
        evidence, called = FakeEvidence(), []
        plans = plans or {}
        refused = PipelineError("could not read from Microsoft Graph (HTTP 403)")

        def part(name, value):
            def answer(*args):
                called.append(name)
                if name == fail:
                    raise refused
                return value

            return answer

        monkeypatch.setattr(
            Job, "make_plan", lambda self: part(self.stack, plans.get(self.stack, []))()
        )
        monkeypatch.setattr(drift, "check_applications", part("applications", (problems, [], {})))
        monkeypatch.setattr(Job, "sign_on_changes", part("sign-on", []))
        monkeypatch.setattr(Job, "provisioning", part("provisioning", ([], [], {})))
        state = grants.State(None, {}, {}, list(changes))
        monkeypatch.setattr(Job, "grant_state", part("grants", state))
        monkeypatch.setattr(Job, "package_state", part("packages", None))
        for name in OUTSIDE:
            monkeypatch.setitem(drift.PARTS, name, part(name, []))
        monkeypatch.setitem(drift.PARTS, "access", part("access", []))
        monkeypatch.setattr(Job, "outputs", lambda self: {})
        monkeypatch.setattr(Job, "evidence", property(lambda self: evidence))
        monkeypatch.setattr(drift, "Job", lambda *a: Job(*a, Shell(), NOW))
        code = drift.run(root, repo, "dev", environment_values(repo.environments["dev"], tmp_path))
        output = dict(x.split("=", 1) for x in (tmp_path / "output").read_text().splitlines())
        return code, output, evidence.saved[output["evidence"]], called

    return build


def test_a_tenant_as_the_files_say_is_clean(scan, capsys):
    code, output, saved, _ = scan()
    assert code == 0
    assert output["result"] == "clean"
    assert output["evidence"] == "drift/dev/20261222T060000Z-7-1.json"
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
    # The scan's job succeeds when it saved its report. The issue job fails for this one.
    assert code == 0
    assert output["result"] == saved["result"] == "incomplete"
    assert json.loads(output["incomplete"]) == saved["incomplete"]
    assert "grants" not in json.loads(output["scanned"])
    assert saved["incomplete"] == {"grants": "could not read from Microsoft Graph (HTTP 403)"}
    # The rest is still read.
    assert "packages" in called
    assert "incomplete: grants" in capsys.readouterr().out


def test_without_the_deploy_stack_nothing_that_needs_it_is_read(scan):
    code, output, saved, called = scan(fail="deploy")
    needs = {"applications", "sign-on", "provisioning", "packages", "graph-grants", "access"}
    assert code == 0
    assert set(saved["incomplete"]) == {"terraform", *needs}
    assert not set(called) & needs
    assert json.loads(output["scanned"]) == [
        "policies",
        "grants",
        # An agent's objects are read without the deploy stack.
        "agents",
        "outside-applications",
        "outside-policies",
        "pipeline-identities",
    ]


def test_an_exception_sets_a_finding_aside_until_it_expires(scan, capsys):
    code, output, saved, _ = scan(plans={"deploy": [WEB, DESCRIPTION]})
    web, described = (f["id"] for f in saved["findings"])
    code, output, saved, _ = scan(
        plans={"deploy": [WEB, DESCRIPTION]},
        exceptions=[
            {"environment": "dev", "finding": web, "reason": "a test", "expires": "2026-12-22"},
            {
                "environment": "dev",
                "finding": described,
                "reason": "a test",
                "expires": "2026-12-21",
            },
            {
                "environment": "dev",
                "finding": "0" * 12,
                "reason": "a test",
                "expires": "2027-01-01",
            },
            # Only in the tenant it names.
            {
                "environment": "test",
                "finding": "1" * 12,
                "reason": "a test",
                "expires": "2027-01-01",
            },
        ],
    )
    assert [f["id"] for f in json.loads(output["findings"])] == [described]
    assert [(f["id"], f["until"]) for f in json.loads(output["excepted"])] == [(web, "2026-12-22")]
    out = capsys.readouterr().out
    assert f"the exception for finding {described} expired on 2026-12-21" in out
    assert f"the exception for finding {'0' * 12} matches nothing" in out
    assert "1" * 12 not in out


# The parts for what the pipeline does not manage, against a tenant faked in full.

GRAPH_SP = grants.Graph(
    "graph",
    {
        name: f"r-{name}"
        for name in (
            "Application.Read.All",
            "Directory.Read.All",
            "Synchronization.Read.All",
            "Policy.Read.All",
            "Application.ReadWrite.OwnedBy",
            "AppRoleAssignment.ReadWrite.All",
            "DelegatedPermissionGrant.ReadWrite.All",
            "Policy.ReadWrite.ConditionalAccess",
            "Directory.ReadWrite.All",
            "Mail.Read",
        )
    },
    {},
)
PREFIX = "repo:owner@1/repository@2"
KNOWN_APP, KNOWN_SP = "00000000-0000-0000-0000-00000000a001", "00000000-0000-0000-0000-00000000a002"
KNOWN_POLICY = "00000000-0000-0000-0000-00000000a003"


@pytest.fixture
def tenant(root, tmp_path, monkeypatch):
    """A Dev scan job whose Graph answers come from a test's own table, by path."""

    def build(answers, outputs=None, known=()):
        repo, _ = repository.load(root)
        repo.policies["drift"]["known"]["dev"] = list(known)
        dev = repo.environments["dev"]
        job = Job(root, repo, "dev", "read", environment_values(dev, tmp_path), Shell(), NOW)
        stacks = outputs or {"deploy": {}, "policy": {}}
        monkeypatch.setattr(Job, "outputs", lambda self: stacks[self.stack])
        monkeypatch.setattr(Job, "token", lambda self, resource: "token")
        monkeypatch.setattr(
            Job, "graph", lambda self: lambda method, path, body=None: answers[path]
        )
        monkeypatch.setattr(grants, "read_graph", lambda token: GRAPH_SP)
        monkeypatch.setattr(drift, "own_subject", lambda job: f"{PREFIX}:environment:dev-read")
        return job

    return build


def lines(found):
    return [(f.severity, f.summary) for f in found]


def test_applications_and_policies_no_file_manages_are_reported(tenant, monkeypatch):
    dev_read = "ab2c42bb-13b4-4476-bcd9-2284cfe32d61"
    monkeypatch.setattr(
        Job,
        "applications",
        lambda self: [
            {"id": "1", "appId": "c1", "notes": "idac:service-desk"},
            {"id": "2", "appId": dev_read, "notes": "Created by bootstrap/terraform."},
            {"id": KNOWN_APP, "appId": "c3", "notes": None},
            {"id": "4", "appId": "c4", "notes": None},
        ],
    )
    policy = "identity/conditionalAccess/policies?$select=id,state"
    gone = "00000000-0000-0000-0000-00000000a004"
    job = tenant(
        {
            policy: {
                "value": [
                    {"id": "p1", "state": "enabled"},
                    {"id": KNOWN_POLICY, "state": "enabled"},
                    {"id": "p3", "state": "disabled"},
                ]
            }
        },
        outputs={"deploy": {}, "policy": {"require-mfa": "p1"}},
        known=[
            {"type": "application", "id": KNOWN_APP, "why": "made before the pipeline"},
            # A Microsoft-managed policy that was meant to stay in report-only.
            {
                "type": "conditionalAccessPolicy",
                "id": KNOWN_POLICY,
                "why": "Microsoft-managed",
                "state": "enabledForReportingButNotEnforced",
            },
            {"type": "conditionalAccessPolicy", "id": gone, "why": "removed", "state": "enabled"},
        ],
    )
    assert lines(drift.outside_applications(job)) == [
        ("high", "an application no file manages: 4, client c4")
    ]
    assert lines(drift.outside_policies(job)) == [
        ("high", f"known policy {KNOWN_POLICY} is enabled, not enabledForReportingButNotEnforced"),
        ("high", "a Conditional Access policy no file manages: p3, disabled"),
        ("low", f"known policy {gone} no longer exists"),
    ]


def identity_answers(repo_root, changed):
    """Graph's answers for each of Dev's pipeline identities, as a bootstrap leaves them, with
    `changed` replacing any of them."""
    dev, _ = repository.load(repo_root)
    answers = {}
    for name, client in dev.environments["dev"]["clientIds"].items():
        fields = "id,passwordCredentials,keyCredentials"
        clean = {"passwordCredentials": [], "keyCredentials": []}
        environment = "dev" if name == "deploy" else f"dev-{name}"
        trust = {
            "issuer": drift.GITHUB,
            "subject": f"{PREFIX}:environment:{environment}",
            "audiences": ["api://AzureADTokenExchange"],
        }
        answers |= {
            f"applications(appId='{client}')?$select={fields}": {"id": f"a-{name}", **clean},
            f"servicePrincipals(appId='{client}')?$select={fields}": {"id": f"s-{name}", **clean},
            f"servicePrincipals(appId='{client}')?$select=id": {"id": f"s-{name}"},
            f"applications/a-{name}/owners?$select=id": {"value": []},
            f"servicePrincipals/s-{name}/owners?$select=id": {"value": []},
            f"applications/a-{name}/federatedIdentityCredentials": {"value": [trust]},
        }
    return answers | changed


def test_a_pipeline_identity_with_a_credential_an_owner_or_another_trust_is_reported(tenant, root):
    dev, _ = repository.load(root)
    read = dev.environments["dev"]["clientIds"]["read"]
    other = {"issuer": drift.GITHUB, "subject": f"{PREFIX}:environment:dev", "audiences": []}
    job = tenant(
        identity_answers(
            root,
            {
                f"applications(appId='{read}')?$select=id,passwordCredentials,keyCredentials": {
                    "id": "a-read",
                    "passwordCredentials": [],
                    "keyCredentials": [{"keyId": "k"}],
                },
                "servicePrincipals/s-deploy/owners?$select=id": {"value": [{"id": "x"}]},
                "applications/a-consent/federatedIdentityCredentials": {"value": [other]},
            },
        )
    )
    assert lines(drift.pipeline_identities(job)) == [
        ("critical", "idac-consent: trusts something other than its own GitHub environment"),
        ("high", "idac-consent: does not trust its own GitHub environment"),
        ("critical", "idac-deploy: its enterprise application has an owner"),
        ("critical", "idac-read: its application has a secret or certificate"),
    ]


def test_every_graph_grant_in_the_tenant_must_have_a_file_that_gives_it(tenant, root):
    given = json.loads((root / drift.PERMISSIONS).read_text())["identities"]
    held = [
        {"principalId": f"s-{name}", "appRoleId": f"r-{p}"}
        for name in ("read", "consent", "policy")
        for p in given[name]
    ]
    held += [
        {"principalId": "s-read", "appRoleId": "r-Directory.ReadWrite.All"},
        {"principalId": "s2", "appRoleId": "r-Mail.Read"},  # A managed application.
        {"principalId": KNOWN_SP, "appRoleId": "r-Mail.Read"},
        {"principalId": "u1", "appRoleId": "r-Mail.Read"},
    ]
    delegated = "oauth2PermissionGrants?$filter=resourceId%20eq%20'graph'"
    delegated += "&$select=clientId,consentType,principalId,scope"
    test1 = "cfe80ff8-04dc-4ba2-b91d-92995b9f389e"
    job = tenant(
        identity_answers(
            root,
            {
                "servicePrincipals/graph/appRoleAssignedTo?$select=principalId,appRoleId": {
                    "value": held
                },
                delegated: {
                    "value": [
                        {"clientId": "s2", "consentType": "AllPrincipals", "scope": "User.Read"},
                        {
                            "clientId": "u2",
                            "consentType": "Principal",
                            "principalId": test1,
                            "scope": "Mail.Send User.Read",
                        },
                    ]
                },
            },
        ),
        outputs={"deploy": {"service-desk": {"service_principal_object_id": "s2"}}, "policy": {}},
        known=[{"type": "servicePrincipal", "id": KNOWN_SP, "why": "made before the pipeline"}],
    )
    file = drift.PERMISSIONS
    gives, lacks = f"which {file} gives it", "does not give it"
    assert lines(drift.graph_grants(job)) == [
        (
            "high",
            f"idac-deploy: does not hold Application.ReadWrite.OwnedBy (application), {gives}",
        ),
        (
            "critical",
            f"idac-read: holds Directory.ReadWrite.All (application), which {file} {lacks}",
        ),
        ("critical", "u1: holds Mail.Read (application), which no file gives it"),
        ("critical", "u2: holds Mail.Send (delegated) for test1, which no file gives it"),
        ("critical", "u2: holds User.Read (delegated) for test1, which no file gives it"),
    ]


def test_access_given_other_than_by_a_package_is_reported(tenant, monkeypatch):
    test1, test2 = "cfe80ff8-04dc-4ba2-b91d-92995b9f389e", "b76cdea9-a6c0-4a05-8328-38d5bc7f6237"
    path = "servicePrincipals/s2/appRoleAssignedTo?$select=principalId,principalType,appRoleId"
    agent = packages.role_id("service-desk", "Agent")
    job = tenant(
        {
            path: {
                "value": [
                    {"principalId": test1, "principalType": "User", "appRoleId": agent},
                    {
                        "principalId": test2,
                        "principalType": "User",
                        "appRoleId": drift.DEFAULT_ACCESS,
                    },
                ]
            }
        },
        outputs={"deploy": {"service-desk": {"service_principal_object_id": "s2"}}, "policy": {}},
    )
    # In a tenant no package file lists, everyone given access was given it by hand.
    monkeypatch.setattr(Job, "package_state", lambda self: None)
    assert lines(drift.access(job)) == [
        ("high", "service-desk: user test1 holds Agent without an access package"),
        ("high", "service-desk: user test2 holds default access without an access package"),
    ]
    # Access that a package gave is the package's.
    monkeypatch.setattr(Job, "package_state", lambda self: "state")
    monkeypatch.setattr(
        packages, "holders", lambda token, state: {(test1, "service-desk", "Agent")}
    )
    assert lines(drift.access(job)) == [
        ("high", "service-desk: user test2 holds default access without an access package")
    ]


# Who made each change, and how long before a scheduled scan the last one ran.


def test_who_made_a_change_comes_from_the_audit_log_once_idac_read_may_read_it(
    tenant, root, monkeypatch
):
    dev, _ = repository.load(root)
    deploy = dev.environments["dev"]["clientIds"]["deploy"]
    test1 = dev.environments["dev"]["users"]["test1"]
    path = "auditLogs/directoryAudits?$filter="
    path += urllib.parse.quote("activityDateTime ge 2026-11-22T06:00:00Z")
    secrets = "Update application - Certificates and secrets management"
    entries = [
        {
            "activityDateTime": "2026-12-20T10:00:00Z",
            "activityDisplayName": "Update application",
            "initiatedBy": {"app": {"appId": deploy}},
            "targetResources": [{"id": "o1"}],
        },
        {
            "activityDateTime": "2026-12-21T09:30:00.123Z",
            "activityDisplayName": secrets,
            "initiatedBy": {"user": {"id": test1, "userPrincipalName": "never.shown@example"}},
            "targetResources": [{"id": "o1"}],
        },
        {
            "activityDateTime": "2026-12-21T11:00:00Z",
            "activityDisplayName": "Add owner to service principal",
            "initiatedBy": {"app": {"appId": "c9"}},
            "targetResources": [{"id": "o2"}, {"id": "o3"}],
        },
    ]
    job = tenant({path: {"value": entries}})
    # Until bootstrap/terraform/permissions.json gives idac-read the permission, nothing is read.
    assert drift.who_changed(job, {"o1"}) == {
        "o1": "not known: idac-read does not hold AuditLog.Read.All yet"
    }
    monkeypatch.setattr(drift, "reads_audit_log", lambda job: True)
    assert drift.who_changed(job, {"o1", "o2", "o9"}) == {
        "o1": f"test1: {secrets}, on 2026-12-21",
        "o2": "application c9: Add owner to service principal, on 2026-12-21",
        "o9": "not found in the last 30 days of the audit log",
    }


def test_only_a_scheduled_scan_reports_a_gap_since_the_one_before(tenant, monkeypatch):
    job = tenant({})
    names = ["drift/dev/20261220T061700Z-5-1.json", "drift/dev/20261221T030000Z-6-1.json"]
    saved = SimpleNamespace(names=lambda prefix: [n for n in names if n.startswith(prefix)])
    monkeypatch.setattr(Job, "evidence", property(lambda self: saved))
    # Started by hand, as every scan is until Phase 8's tenant work starts.
    assert drift.missed_since(job, "drift/dev/") == ""
    job.env["GITHUB_EVENT_NAME"] = "schedule"
    assert drift.missed_since(job, "drift/dev/") == "2026-12-21T03:00:00+00:00"
    names.append("drift/dev/20261221T061700Z-7-1.json")
    assert drift.missed_since(job, "drift/dev/") == ""
