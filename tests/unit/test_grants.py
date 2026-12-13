"""The grants a release plans, makes, and reads back, against an imitation of Microsoft Graph."""

import http.client
import json
import urllib.parse

import pytest

from entra_iac import grants, repository
from entra_iac.grants import GrantError

GRAPH_ID = "graph-sp"
# The applications as a tenant holds them. service-desk-scim has no enterprise application yet.
APPS = [
    {"id": "1", "appId": "c1", "notes": "idac:saml-demo"},
    {"id": "2", "appId": "c2", "notes": "idac:service-desk"},
    {"id": "3", "appId": "c3", "notes": "idac:service-desk-scim"},
]
ENTERPRISE = {"c1": "s1", "c2": "s2"}


@pytest.fixture
def repo(root):
    return repository.load(root)[0]


class Tenant:
    """Answers Graph's questions about grants, and records every write."""

    def __init__(self, repo, roles=None, delegated=None, fail=None, pages=1):
        recorded = repo.graph_permissions
        self.graph = {
            "id": GRAPH_ID,
            "appRoles": [
                {"id": ids["application"], "value": name}
                for name, ids in recorded.items()
                if "application" in ids
            ],
            "oauth2PermissionScopes": [
                {"id": ids["delegated"], "value": name}
                for name, ids in recorded.items()
                if "delegated" in ids
            ],
        }
        self.roles = roles or {}  # Enterprise ID -> its app role assignments
        self.delegated = delegated or {}  # Enterprise ID -> its delegated grants
        self.fail, self.pages, self.writes = fail, pages, []

    def call(self, method, url, token="", data=None, **headers):
        path = urllib.parse.unquote(url.split("/v1.0/", 1)[1])
        if method != "GET":
            self.writes.append((method, path, json.loads(data) if data else None))
            return {"POST": 201}.get(method, 204), b""
        if self.fail and self.fail in path:
            return 403, b'{"error": {"code": "Authorization_RequestDenied"}}'
        if path.startswith(f"servicePrincipals(appId='{grants.GRAPH_APP_ID}')"):
            return 200, json.dumps(self.graph).encode()
        if path.startswith("servicePrincipals?$filter=appId eq "):
            client = path.split("'")[1]
            found = [{"id": ENTERPRISE[client]}] if client in ENTERPRISE else []
            return 200, json.dumps({"value": found}).encode()
        if "/appRoleAssignments" in path:
            return self.page(self.roles.get(path.split("/")[1], []), url)
        if path.startswith("oauth2PermissionGrants?$filter=clientId eq "):
            return self.page(self.delegated.get(path.split("'")[1], []), url)
        raise AssertionError(f"unexpected read: {path}")

    def page(self, items, url):
        """Split a list across pages, as Graph does, to prove that every page is read."""
        if self.pages == 1 or "skiptoken" in url:
            return 200, json.dumps({"value": items[1:] if "skiptoken" in url else items}).encode()
        body = {"value": items[:1], "@odata.nextLink": url + "&$skiptoken=2"}
        return 200, json.dumps(body).encode()


def install(monkeypatch, tenant):
    monkeypatch.setattr(grants.signin, "call", tenant.call)
    return tenant


def role(name, assignment="a1", resource=GRAPH_ID):
    ids = repository.load(repository.Path(__file__).parents[2])[0].graph_permissions
    return {"id": assignment, "appRoleId": ids[name]["application"], "resourceId": resource}


def delegated(scope, consent="AllPrincipals", resource=GRAPH_ID, grant="g1"):
    return {"id": grant, "consentType": consent, "resourceId": resource, "scope": scope}


def test_what_the_files_ask_for_is_planned_as_new_grants(monkeypatch, repo):
    install(monkeypatch, Tenant(repo))
    state = grants.read_state("token", repo, APPS)
    assert state.changes == [
        grants.change("service-desk", "grant", "application", "User.Read.All"),
        grants.change("service-desk", "grant", "delegated", "User.Read"),
    ]
    assert state.targets["service-desk"] == grants.Target("s2", "c2", "2")
    assert state.targets["service-desk-scim"] is None


def test_an_application_this_release_makes_gets_all_its_grants(monkeypatch, repo):
    install(monkeypatch, Tenant(repo))
    state = grants.read_state("token", repo, [a for a in APPS if a["id"] != "2"])
    assert state.targets["service-desk"] is None
    assert [c["action"] for c in state.changes] == ["grant", "grant"]


def test_nothing_changes_once_the_grants_match(monkeypatch, repo):
    tenant = Tenant(
        repo,
        roles={"s2": [role("User.Read.All")]},
        delegated={"s2": [delegated("User.Read")]},
    )
    install(monkeypatch, tenant)
    state = grants.read_state("token", repo, APPS)
    assert state.changes == []
    assert state.found["service-desk"].present() == {
        ("application", "User.Read.All"),
        ("delegated", "User.Read"),
    }


def test_a_graph_grant_nobody_asked_for_is_revoked(monkeypatch, repo):
    tenant = Tenant(
        repo,
        roles={"s2": [role("User.Read.All"), role("Group.Read.All", "a2")], "s1": []},
        delegated={"s2": [delegated("User.Read openid")]},
    )
    install(monkeypatch, tenant)
    assert grants.read_state("token", repo, APPS).changes == [
        grants.change("service-desk", "revoke", "application", "Group.Read.All"),
        grants.change("service-desk", "revoke", "delegated", "openid"),
    ]


@pytest.mark.parametrize(
    ("roles", "consents", "reason"),
    [
        ([role("User.Read.All", resource="other-api")], [], "an application permission to another"),
        (
            [],
            [delegated("User.Read", resource="other-api")],
            "delegated permissions to another API",
        ),
        (
            [],
            [delegated("User.Read", consent="Principal")],
            "delegated permissions that one person",
        ),
    ],
)
def test_grants_the_pipeline_does_not_manage_stop_the_plan(
    monkeypatch, repo, roles, consents, reason
):
    install(monkeypatch, Tenant(repo, roles={"s1": roles}, delegated={"s1": consents}))
    with pytest.raises(GrantError, match=f"an administrator must remove .*saml-demo: {reason}"):
        grants.read_state("token", repo, APPS)


@pytest.mark.parametrize("unreadable", ["appRoleAssignments", "oauth2PermissionGrants"])
def test_a_grant_that_cannot_be_read_stops_the_plan(monkeypatch, repo, unreadable):
    install(monkeypatch, Tenant(repo, fail=unreadable))
    with pytest.raises(GrantError, match=r"\(HTTP 403\), so the plan is incomplete"):
        grants.read_state("token", repo, APPS)


def test_every_page_of_grants_is_read(monkeypatch, repo):
    tenant = Tenant(
        repo,
        roles={"s2": [role("User.Read.All"), role("Group.Read.All", "a2")]},
        delegated={"s2": [delegated("User.Read")]},
        pages=2,
    )
    install(monkeypatch, tenant)
    found = grants.read_state("token", repo, APPS).found["service-desk"]
    assert set(found.roles) == {"User.Read.All", "Group.Read.All"}


def test_a_recorded_id_that_is_not_graphs_stops_the_plan(monkeypatch, repo):
    tenant = Tenant(repo)
    tenant.graph["appRoles"][0]["id"] = "something-else"
    install(monkeypatch, tenant)
    with pytest.raises(GrantError, match="is not Microsoft Graph's"):
        grants.read_state("token", repo, APPS)


def test_two_applications_with_one_key_stop_the_plan(monkeypatch, repo):
    install(monkeypatch, Tenant(repo))
    with pytest.raises(GrantError, match="more than one application has this key"):
        grants.read_state("token", repo, [*APPS, {**APPS[1], "id": "9", "appId": "c9"}])


# Making the grants


def state_with(found, changes):
    graph = grants.Graph(GRAPH_ID, {"User.Read.All": "r-users", "Group.Read.All": "r-groups"}, {})
    targets = {"service-desk": grants.Target("s2", "c2", "2")}
    return grants.State(graph, targets, {"service-desk": found}, changes)


def change(action, kind, permission):
    return grants.change("service-desk", action, kind, permission)


def test_an_application_permission_is_granted_and_revoked(monkeypatch, repo):
    tenant = install(monkeypatch, Tenant(repo))
    found = grants.Found({"Group.Read.All": "a2"})
    record = []
    plan = [
        change("grant", "application", "User.Read.All"),
        change("revoke", "application", "Group.Read.All"),
    ]
    grants.apply("token", state_with(found, plan), record.append)
    assert tenant.writes == [
        (
            "POST",
            "servicePrincipals/s2/appRoleAssignments",
            {"principalId": "s2", "resourceId": GRAPH_ID, "appRoleId": "r-users"},
        ),
        ("DELETE", "servicePrincipals/s2/appRoleAssignments/a2", None),
    ]
    assert [(r["permission"], r["status"]) for r in record] == [
        ("User.Read.All", 201),
        ("Group.Read.All", 204),
    ]


@pytest.mark.parametrize(
    ("found", "plan", "write"),
    [
        (
            grants.NOTHING,
            [change("grant", "delegated", "User.Read"), change("grant", "delegated", "openid")],
            (
                "POST",
                "oauth2PermissionGrants",
                {
                    "clientId": "s2",
                    "consentType": "AllPrincipals",
                    "resourceId": GRAPH_ID,
                    "scope": "User.Read openid",
                },
            ),
        ),
        (
            grants.Found({}, "g1", frozenset({"User.Read", "openid"})),
            [change("revoke", "delegated", "openid"), change("grant", "delegated", "profile")],
            ("PATCH", "oauth2PermissionGrants/g1", {"scope": "User.Read profile"}),
        ),
        (
            grants.Found({}, "g1", frozenset({"User.Read"})),
            [change("revoke", "delegated", "User.Read")],
            ("DELETE", "oauth2PermissionGrants/g1", None),
        ),
    ],
)
def test_delegated_permissions_share_one_grant_for_everyone(monkeypatch, repo, found, plan, write):
    tenant = install(monkeypatch, Tenant(repo))
    record = []
    grants.apply("token", state_with(found, plan), record.append)
    assert tenant.writes == [write]
    assert len(record) == len(plan)


def test_a_refused_grant_stops_at_once_and_is_recorded(monkeypatch, repo):
    tenant = install(monkeypatch, Tenant(repo))
    monkeypatch.setattr(grants.signin, "call", lambda *a, **k: (403, b"{}"))
    record = []
    plan = [
        change("grant", "application", "User.Read.All"),
        change("grant", "application", "Group.Read.All"),
    ]
    with pytest.raises(
        GrantError, match=r"Entra refused to grant service-desk: User.Read.All .*403"
    ):
        grants.apply("token", state_with(grants.NOTHING, plan), record.append)
    assert [(r["permission"], r["status"]) for r in record] == [("User.Read.All", 403)]
    assert tenant.writes == []


def test_nothing_is_granted_to_an_application_without_an_enterprise_application(monkeypatch, repo):
    tenant = install(monkeypatch, Tenant(repo))
    state = state_with(grants.NOTHING, [change("grant", "application", "User.Read.All")])
    state.targets["service-desk"] = None
    with pytest.raises(GrantError, match="has no enterprise application"):
        grants.apply("token", state, [].append)
    assert tenant.writes == []


def test_an_approval_covers_the_objects_as_well_as_the_changes():
    plan = [change("grant", "application", "User.Read.All")]
    assert grants.digest(plan, {"service-desk": "2/s2"}) != grants.digest(
        plan, {"service-desk": "9/s9"}
    )
    assert state_with(grants.NOTHING, plan).bound() == {"service-desk": "2/s2"}


@pytest.mark.parametrize(
    "plan",
    [
        [
            change("grant", "application", "User.Read.All"),
            change("grant", "application", "Group.Read.All"),
        ],
        [change("grant", "delegated", "User.Read")],
    ],
)
@pytest.mark.parametrize(
    "failure",
    [TimeoutError("timed out"), http.client.IncompleteRead(b"{")],
    ids=["no answer", "an answer cut off"],
)
def test_a_request_without_a_whole_answer_is_recorded_as_unknown(monkeypatch, repo, plan, failure):
    sent = []

    def broken(*args, **kwargs):
        sent.append(args[:2])
        raise failure

    monkeypatch.setattr(grants.signin, "call", broken)
    record = []
    with pytest.raises(GrantError, match="may or may not have happened"):
        grants.apply("token", state_with(grants.NOTHING, plan), record.append)
    assert [(r["permission"], r["status"]) for r in record] == [(plan[0]["permission"], "unknown")]
    # Nothing more is sent after a request whose outcome is not known.
    assert len(sent) == 1
