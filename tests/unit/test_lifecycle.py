from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from entra_iac import grants, lifecycle, repository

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
