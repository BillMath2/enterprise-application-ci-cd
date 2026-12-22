import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from entra_iac import grants, lifecycle, plan_rules, repository, synchronization

NOW = datetime(2026, 12, 22, 6, tzinfo=UTC)
HOUR = timedelta(hours=1)


class FakeEvidence:
    def __init__(self, *names):
        self.saved = dict.fromkeys(names)

    def names(self, prefix):
        return [n for n in self.saved if n.startswith(prefix)]

    def add(self, name, content):
        assert name not in self.saved, "evidence is never replaced"
        self.saved[name] = content


def job(root, now=NOW, run="9-1", **lifecycles):
    repo, _ = repository.load(root)
    for key, state in lifecycles.items():
        repo.applications[key.replace("_", "-")]["lifecycle"] = state
    return SimpleNamespace(repo=repo, environment="dev", now=now, run=run, commit="c" * 40)


def name(key, when, state, run="1-1"):
    return f"retirements/dev/{key}/{when:%Y%m%dT%H%M%SZ}-{state}-{run}.json"


def test_the_quarantine_starts_when_verify_first_passes_and_a_return_to_active_ends_it():
    start = NOW - 30 * HOUR
    records = [(start - 10 * HOUR, "retiring"), (start - 5 * HOUR, "active"), (start, "retiring")]
    # A later pass while still retiring changes nothing.
    assert lifecycle.since([*records, (start + HOUR, "retiring")]) == start
    assert lifecycle.since([*records, (start + HOUR, "active")]) is None
    assert lifecycle.since([]) is None


def test_verify_records_the_start_once_and_the_end_on_a_return_to_active(root):
    evidence = FakeEvidence()
    lines = lifecycle.record(job(root, service_desk="retiring"), evidence)
    started = name("service-desk", NOW, "retiring", "9-1")
    assert list(evidence.saved) == [started]
    assert lines == [
        "service-desk: retiring since 2026-12-22 06:00 UTC; it may be retired here from "
        "2026-12-23 06:00 UTC"
    ]
    # An unrelated release later does not restart it.
    later = job(root, NOW + 5 * HOUR, "10-1", service_desk="retiring")
    assert lifecycle.record(later, evidence) == lines
    assert list(evidence.saved) == [started]
    # Back to active ends it, and the next retirement starts a new one.
    back = job(root, NOW + 6 * HOUR, "11-1")
    assert lifecycle.record(back, evidence) == [
        "service-desk: active again, so its quarantine has ended"
    ]
    again = job(root, NOW + 7 * HOUR, "12-1", service_desk="retiring")
    assert lifecycle.record(again, evidence)[0].startswith(
        "service-desk: retiring since 2026-12-22 13:00 UTC"
    )


def test_the_dependency_report_lists_what_still_depends_on_a_retiring_application(root):
    test1, guest = "cfe80ff8-04dc-4ba2-b91d-92995b9f389e", "00000000-0000-0000-0000-0000000000f1"
    answers = {
        "servicePrincipals/s2/appRoleAssignedTo?$select=principalId,principalType": {
            "value": [
                {"principalId": test1, "principalType": "User"},
                {"principalId": guest, "principalType": "User"},
                {"principalId": "g1", "principalType": "Group"},
            ]
        },
        f"users/{test1}?$select=userType": {"userType": "Member"},
        f"users/{guest}?$select=userType": {"userType": "Guest"},
        "servicePrincipals/s2?$select=keyCredentials": {
            "keyCredentials": [{"endDateTime": "2027-06-30T00:00:00Z"}]
        },
    }
    scan = job(root, service_desk="retiring")
    scan.root = root
    scan.outputs = lambda: {
        "service-desk": {"service_principal_object_id": "s2", "client_id": "c2"}
    }
    scan.graph = lambda: lambda method, path, body=None: answers[path]
    state = grants.State(
        None, {}, {"service-desk": grants.Found({"User.Read.All": "a1"}, "g", frozenset())}, []
    )
    report, lines = lifecycle.dependencies(scan, state)
    assert report["service-desk"]["assignments"] == 3
    assert lines == [
        "service-desk: 1 Graph grant(s); 3 assignment(s), 1 to guests; packages: none; "
        "1 certificate(s), the last ending 2027-06-30; sign-ins in the last 30 days: not known: "
        "idac-read does not hold AuditLog.Read.All yet"
    ]
    # Nothing is read in a release that retires nothing.
    assert lifecycle.dependencies(job(root), state) == ({}, [])


def test_a_retiring_application_wants_none_of_its_grants(root):
    repo, _ = repository.load(root)
    repo.applications["service-desk"]["lifecycle"] = "retiring"
    repo.applications["saml-demo"]["lifecycle"] = "retired"
    wanted = grants.wanted(repo)
    assert wanted["service-desk"] == set()
    assert "saml-demo" not in wanted


# Retired, and coming back

DEPLOY = "71aeccec-4784-4b19-b609-76f825274398"
APP_ID, SP_ID = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000b1"
ADDRESS = 'module.application["{}"].{}.this'


def deleting(key, app=APP_ID, sp=SP_ID):
    """What Terraform plans when a retired application leaves the files' set."""
    return [
        {
            "address": ADDRESS.format(key, "azuread_application"),
            "type": "azuread_application",
            "actions": ["delete"],
            "before": {"object_id": app, "client_id": f"c-{key}"},
            "after": None,
            "importing": None,
        },
        {
            "address": ADDRESS.format(key, "azuread_service_principal"),
            "type": "azuread_service_principal",
            "actions": ["delete"],
            "before": {"object_id": sp},
            "after": None,
            "importing": None,
        },
    ]


@pytest.fixture
def tenant(root, monkeypatch):
    """A Dev plan job, as idac-read, whose Graph and sample app answer from a test's table."""

    def build(answers, now=NOW, held=grants.NOTHING, active=0, **lifecycles):
        scan = job(root, now, **lifecycles)
        scan.manifest = scan.repo.environments["dev"]
        scan.token = lambda resource: "token"
        scan.graph = lambda: lambda method, path, body=None: answers.get(path, {"value": []})
        monkeypatch.setattr(grants, "read_graph", lambda token: None)
        monkeypatch.setattr(grants, "read_found", lambda token, target, graph: held)
        body = json.dumps({"accounts": {"active": active, "disabled": 3}}).encode()
        monkeypatch.setattr(lifecycle.signin, "call", lambda method, url: (200, body))
        return scan

    return build


def owners(*ids):
    return {"value": [{"id": i} for i in ids]}


def clean(key="service-desk"):
    """Graph's answers once nothing depends on the application any more."""
    return {
        f"applications/{APP_ID}/owners?$select=id": owners(DEPLOY),
        f"servicePrincipals/{SP_ID}/owners?$select=id": owners(DEPLOY),
    }


RETIRING_SINCE = {"service-desk": [(NOW - 25 * HOUR, "retiring")]}


def test_a_retired_application_is_deleted_only_once_nothing_depends_on_it(tenant):
    ready = tenant(clean(), service_desk="retired")
    assert lifecycle.retirement_problems(ready, deleting("service-desk"), RETIRING_SINCE) == []
    # Straight from active: it was never retiring here.
    assert lifecycle.retirement_problems(ready, deleting("service-desk"), {}) == [
        "service-desk: was never retiring here, so it cannot be retired yet"
    ]
    answers = {
        **clean(),
        f"servicePrincipals/{SP_ID}/owners?$select=id": owners(DEPLOY, "someone"),
        f"servicePrincipals/{SP_ID}/appRoleAssignedTo?$select=id": {"value": [{"id": "x"}]},
        "identity/conditionalAccess/policies?$select=id,conditions": {
            "value": [{"conditions": {"applications": {"excludeApplications": ["c-service-desk"]}}}]
        },
    }
    early = {"service-desk": [(NOW - 2 * HOUR, "retiring")]}
    held = grants.Found({"User.Read.All": "a1"})
    busy = tenant(answers, held=held, service_desk="retired")
    assert lifecycle.retirement_problems(busy, deleting("service-desk"), early) == [
        "service-desk: its quarantine here ends at 2026-12-23 04:00 UTC",
        "service-desk: idac-deploy must be the only owner of what is deleted",
        "service-desk: still holds grants",
        "service-desk: 1 still have access to it",
        "service-desk: a Conditional Access policy still names it",
    ]


def test_its_provisioned_accounts_must_all_be_disabled_first(tenant):
    scim = tenant(clean(), active=2, service_desk_scim="retired")
    assert lifecycle.accounts_problems(scim, "service-desk-scim") == [
        "service-desk-scim: 2 account(s) it provisions are still active"
    ]
    assert (
        lifecycle.accounts_problems(tenant({}, service_desk_scim="retired"), "service-desk-scim")
        == []
    )


def test_one_retirement_in_each_release(tenant):
    both = tenant(clean(), service_desk="retired", saml_demo="retired")
    found = {**RETIRING_SINCE, "saml-demo": RETIRING_SINCE["service-desk"]}
    changes = deleting("service-desk") + deleting("saml-demo", "a2", "b2")
    assert "one retirement in each release, not saml-demo; service-desk" in (
        lifecycle.retirement_problems(both, changes, found)
    )


def test_only_a_retired_application_whose_quarantine_passed_may_be_deleted(root):
    retired = job(root, service_desk="retired")
    passed = lifecycle.deletable(retired, RETIRING_SINCE)
    assert passed == {"service-desk"}
    assert lifecycle.deletable(retired, {"service-desk": [(NOW - HOUR, "retiring")]}) == set()
    repo, _ = repository.load(root)

    def refused(allowed):
        return plan_rules.check(
            plan_rules.changes(
                {
                    "resource_changes": [
                        {"address": c["address"], "mode": "managed", "type": c["type"], "change": c}
                        for c in deleting("service-desk")
                    ]
                }
            ),
            "dev",
            "deploy",
            repo.policies,
            [],
            DEPLOY,
            NOW.date(),
            allowed,
        )

    assert refused(passed) == []
    assert all("Retire it through its lifecycle" in p for p in refused(frozenset()))


def test_it_comes_back_only_as_its_original_objects(root):
    evidence = FakeEvidence()
    deleted_at = job(root, service_desk="retired")
    deleted_at.evidence = evidence
    lifecycle.record_retired(deleted_at, deleting("service-desk"))
    [saved] = evidence.saved
    assert saved.endswith(f"-retired-9-1-app-{APP_ID}-sp-{SP_ID}.json")
    found = lifecycle.history(list(evidence.saved))
    assert lifecycle.was_retired(found) == {"service-desk"}

    back = job(root)
    back.evidence = evidence
    restore = {"application": APP_ID, "servicePrincipal": SP_ID}
    back.repo.applications["service-desk"]["environments"]["dev"]["restore"] = restore
    assert lifecycle.restore_problems(back, [], found) == []
    restore["servicePrincipal"] = "00000000-0000-0000-0000-0000000000b2"
    assert lifecycle.restore_problems(back, [], found) == [
        "service-desk: restore must list the objects recorded when it was last retired here"
    ]
    # A plain revert would make it again, with new IDs.
    back.repo.applications["service-desk"]["environments"]["dev"].pop("restore")
    made = [{**c, "actions": ["create"], "before": None} for c in deleting("service-desk")]
    assert len(lifecycle.restore_problems(back, made, found)) == 2


def test_a_restored_application_waits_for_entra_to_bring_back_its_provisioning_job():
    settings = {"on": True, "endpoint": "https://x/scim", "users": {}, "restored": True}
    waiting = synchronization.Found("s2")
    assert synchronization.changes("service-desk-scim", settings, waiting, "dev") == ([], [])
    assert synchronization.describe("service-desk-scim", settings, waiting) == (
        "service-desk-scim: restored, and waiting for Entra to bring back its provisioning job"
    )
