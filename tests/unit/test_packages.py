"""The access packages a release plans, makes, and reads back, against an imitation of Graph.

The requests and answers follow the examples in Microsoft's Graph v1.0 reference. They are
tried against a real catalog when Phase 7's tenant work starts.
"""

import copy
import http.client
import json
import urllib.parse
from datetime import UTC, datetime

import pytest

from entra_iac import packages, repository
from entra_iac.packages import EM, PackageError, role_id

CATALOG = "catalog-1"
# Each application's enterprise application, as the pipeline finds it.
ENTERPRISE = {"service-desk": "sp-desk", "service-desk-scim": "sp-scim"}
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)


def package(key, display, role, other):
    return {
        "key": key,
        "displayName": display,
        "purpose": f"{display}s of the sample service desk",
        "roles": [
            {"application": "service-desk", "role": role},
            {"application": "service-desk-scim", "role": role},
        ],
        "requestors": ["test1"],
        "approvers": ["admin"],
        "expiresAfter": "P1D",
        "review": {"every": "week", "reviewers": ["admin"]},
        "incompatibleWith": [other],
        "environments": ["dev"],
    }


@pytest.fixture
def repo(root):
    """The real files, with the two packages the plan describes, which no file holds yet."""
    repo = repository.load(root)[0]
    repo.applications["service-desk-scim"]["roles"] = ["Agent", "Administrator"]
    repo.access_packages = {
        "service-desk-agent": package(
            "service-desk-agent", "Service desk agent", "Agent", "service-desk-administrator"
        ),
        "service-desk-administrator": package(
            "service-desk-administrator",
            "Service desk administrator",
            "Administrator",
            "service-desk-agent",
        ),
    }
    return repo


@pytest.fixture
def users(repo):
    return repo.environments["dev"]["users"]


class Tenant:
    """Holds a catalog's applications and packages, answers Graph's questions about them, and
    keeps every write, so that what was written can be read back."""

    def __init__(self):
        self.resources = [
            {
                "id": f"res-{key}",
                "originId": sp,
                "originSystem": "AadApplication",
                "roles": [
                    {
                        "id": f"cr-{key}-{r}",
                        "originId": role_id(key, r),
                        "originSystem": "AadApplication",
                    }
                    for r in ("Agent", "Administrator")
                ],
                "scopes": [{"id": f"scope-{key}", "originId": sp, "isRootScope": True}],
            }
            for key, sp in ENTERPRISE.items()
        ]
        self.packages, self.scopes, self.policies, self.excludes = {}, {}, {}, {}
        self.assignments, self.requests = {}, {}
        self.writes, self.count = [], 0
        self.fail = self.refuse = self.drop = None

    def new_id(self, kind):
        self.count += 1
        return f"{kind}-{self.count}"

    def call(self, method, url, token="", data=None, **headers):
        path = urllib.parse.unquote(url.split("/v1.0/", 1)[1])
        body = json.loads(data) if data else None
        if method != "GET":
            self.writes.append((method, path, body))
            if self.drop and self.drop in path:
                raise http.client.IncompleteRead(b"")
            if self.refuse and self.refuse in path:
                return 403, b'{"error": {"code": "Authorization_RequestDenied"}}'
            return self.write(method, path.removeprefix(f"{EM}/"), body)
        if self.fail and self.fail in path:
            return 403, b'{"error": {"code": "Authorization_RequestDenied"}}'
        return 200, json.dumps(self.read(path.removeprefix(f"{EM}/"))).encode()

    def read(self, path):
        if path == f"catalogs/{CATALOG}/resources?$expand=roles,scopes":
            return {"value": self.resources}
        if path == f"accessPackages?$filter=catalog/id eq '{CATALOG}'":
            return {"value": list(self.packages.values())}
        if path.startswith("assignmentPolicies?$filter=accessPackage/id eq "):
            ref = path.split("'")[1]
            mine = [p for p in self.policies.values() if p["accessPackage"]["id"] == ref]
            return {"value": [{"id": p["id"], "displayName": p["displayName"]} for p in mine]}
        if path.startswith("assignmentPolicies/"):
            return self.policies[path.split("/")[1]]
        for kind, held in (
            ("assignments", self.assignments),
            ("assignmentRequests", self.requests),
        ):
            if path.startswith(f"{kind}?$filter=accessPackage/id eq "):
                ref = path.split("'")[1]
                return {"value": [a for a in held.values() if a["accessPackage"]["id"] == ref]}
        ref, _, rest = path.removeprefix("accessPackages/").partition("/")
        if rest == "incompatibleAccessPackages":
            return {"value": [{"id": i} for i in sorted(self.excludes.get(ref, ()))]}
        ref = ref.split("?")[0]
        return {**self.packages[ref], "resourceRoleScopes": list(self.scopes.get(ref, {}).values())}

    def write(self, method, path, body):
        parts = path.split("/")
        if method == "POST" and path == "accessPackages":
            ref = self.new_id("pkg")
            self.packages[ref] = {k: body[k] for k in ("displayName", "description", "isHidden")}
            self.packages[ref]["id"] = ref
            return 201, json.dumps({"id": ref}).encode()
        if method == "PATCH":
            self.packages[parts[1]].update(body)
            return 204, b""
        if parts[2:3] == ["resourceRoleScopes"]:
            scopes = self.scopes.setdefault(parts[1], {})
            if method == "DELETE":
                del scopes[parts[3]]
                return 204, b""
            ref = f"{body['role']['id']}_{body['scope']['id']}"
            role = {k: v for k, v in body["role"].items() if k != "resource"}
            scopes[ref] = {"id": ref, "role": role, "scope": body["scope"]}
            return 201, json.dumps({"id": ref}).encode()
        if method == "DELETE" and len(parts) == 2:
            ({"assignmentPolicies": self.policies, "accessPackages": self.packages})[parts[0]].pop(
                parts[1]
            )
            return 204, b""
        if parts[0] == "assignmentRequests":
            if parts[2:3] == ["cancel"]:
                self.requests[parts[1]]["state"] = "canceled"
                return 200, b""
            self.assignments[body["assignment"]["id"]]["state"] = "expired"
            return 201, json.dumps({"id": self.new_id("request")}).encode()
        if parts[0] == "assignmentPolicies":
            if method == "POST":
                ref = self.new_id("policy")
                self.policies[ref] = {**body, "id": ref}
                return 201, json.dumps({"id": ref}).encode()
            self.policies[parts[1]] = copy.deepcopy(body)
            return 200, json.dumps({"id": parts[1]}).encode()
        if parts[2:3] == ["incompatibleAccessPackages"]:
            excludes = self.excludes.setdefault(parts[1], set())
            if method == "POST":
                excludes.add(body["@odata.id"].rsplit("/", 1)[1])
            else:
                excludes.discard(parts[3])
            return 204, b""
        raise AssertionError(f"unexpected {method} {path}")


@pytest.fixture
def tenant(monkeypatch):
    tenant = Tenant()
    monkeypatch.setattr(packages.signin, "call", tenant.call)
    return tenant


def state(repo):
    return packages.read_state("token", repo, "dev", CATALOG, ENTERPRISE)


def apply(repo, users, found=None):
    recorded = []
    packages.apply("token", found or state(repo), users, recorded.append, NOW)
    return recorded


def test_a_role_id_is_the_one_terraform_gives():
    # terraform/stacks/deploy/tests/applications.tftest.hcl pins the same value.
    assert role_id("example", "Agent") == "b29b979c-2ae5-5777-bcbc-c9ac2c5ea751"


def test_a_tenant_no_package_lists_wants_none(repo):
    assert packages.wanted(repo, "dev")
    assert packages.wanted(repo, "prod") == {}


def test_an_empty_catalog_gets_both_packages_in_order(tenant, repo):
    changes = state(repo).changes
    actions = [c["action"] for c in changes]
    assert actions == sorted(actions, key=packages.ORDER.index)
    assert [packages.summary(c) for c in changes] == [
        "create service-desk-administrator",
        "create service-desk-agent",
        "add-role service-desk-administrator: service-desk Administrator",
        "add-role service-desk-administrator: service-desk-scim Administrator",
        "add-role service-desk-agent: service-desk Agent",
        "add-role service-desk-agent: service-desk-scim Agent",
        "create-policy service-desk-administrator",
        "create-policy service-desk-agent",
        "add-incompatible service-desk-administrator: service-desk-agent",
        "add-incompatible service-desk-agent: service-desk-administrator",
    ]


def test_what_is_made_reads_back_as_no_changes(tenant, repo, users):
    recorded = apply(repo, users)
    assert len(recorded) == 10 and {r["status"] for r in recorded} == {201, 204}
    assert state(repo).changes == []


def test_a_package_is_made_in_the_catalog_with_its_key(tenant, repo, users):
    apply(repo, users)
    method, path, body = tenant.writes[0]
    assert (method, path) == ("POST", f"{EM}/accessPackages")
    assert body == {
        "displayName": "Service desk administrator",
        "description": "Service desk administrators of the sample service desk "
        "(idac:service-desk-administrator)",
        "isHidden": False,
        "catalog": {"id": CATALOG},
    }


def test_a_role_is_added_from_the_catalogs_own_ids(tenant, repo, users):
    apply(repo, users)
    _, path, body = tenant.writes[2]
    assert path == f"{EM}/accessPackages/pkg-1/resourceRoleScopes"
    assert body == {
        "role": {
            "id": "cr-service-desk-Administrator",
            "originId": role_id("service-desk", "Administrator"),
            "originSystem": "AadApplication",
            "resource": {
                "id": "res-service-desk",
                "originId": "sp-desk",
                "originSystem": "AadApplication",
            },
        },
        "scope": {
            "id": "scope-service-desk",
            "originId": "sp-desk",
            "originSystem": "AadApplication",
            "isRootScope": True,
        },
    }


def test_a_policy_names_its_accounts_by_id_and_keeps_its_waits_short(tenant, repo, users):
    apply(repo, users)
    body = next(b for m, p, b in tenant.writes if p == f"{EM}/assignmentPolicies")
    test1 = {"@odata.type": "#microsoft.graph.singleUser", "userId": users["test1"]}
    admin = {"@odata.type": "#microsoft.graph.singleUser", "userId": users["admin"]}
    assert body["allowedTargetScope"] == "specificDirectoryUsers"
    assert body["specificAllowedTargets"] == [test1]
    assert body["expiration"] == {"type": "afterDuration", "duration": "P1D"}
    assert body["requestorSettings"]["enableTargetsToSelfAddAccess"] is True
    assert body["requestorSettings"]["enableOnBehalfRequestorsToAddAccess"] is False
    approval = body["requestApprovalSettings"]
    assert approval["isApprovalRequiredForAdd"] is True
    assert [s["primaryApprovers"] for s in approval["stages"]] == [[admin]]
    assert approval["stages"][0]["durationBeforeAutomaticDenial"] == "P1D"
    review = body["reviewSettings"]
    assert review["isEnabled"] is True and review["primaryReviewers"] == [admin]
    assert review["schedule"]["startDateTime"] == "2027-01-04T10:00:00Z"
    assert review["schedule"]["expiration"] == {"type": "afterDuration", "duration": "P1D"}
    assert review["schedule"]["recurrence"]["pattern"]["type"] == "weekly"
    assert body["accessPackage"] == {"id": "pkg-1"}


def test_packages_exclude_each_other_by_reference(tenant, repo, users):
    apply(repo, users)
    method, path, body = tenant.writes[-1]
    assert (method, path) == ("POST", f"{EM}/accessPackages/pkg-2/incompatibleAccessPackages/$ref")
    assert body == {"@odata.id": f"{packages.GRAPH}/{EM}/accessPackages/pkg-1"}


def test_a_policy_changed_by_hand_is_put_back_keeping_its_review_date(tenant, repo, users):
    apply(repo, users)
    policy = next(iter(tenant.policies.values()))
    policy["requestApprovalSettings"]["stages"][0]["primaryApprovers"][0]["userId"] = users["test2"]
    policy["reviewSettings"]["schedule"]["startDateTime"] = "2027-01-02T08:00:00Z"
    found = state(repo)
    assert [packages.summary(c) for c in found.changes] == [
        "update-policy service-desk-administrator: approvers"
    ]
    tenant.writes.clear()
    apply(repo, users, found)
    method, path, body = tenant.writes[0]
    assert (method, path) == ("PUT", f"{EM}/assignmentPolicies/{policy['id']}")
    assert body["id"] == policy["id"] and body["automaticRequestSettings"] is None
    assert body["reviewSettings"]["schedule"]["startDateTime"] == "2027-01-02T08:00:00Z"
    assert state(repo).changes == []


@pytest.mark.parametrize(
    ("change", "fields"),
    [
        (lambda p: p.update(allowedTargetScope="allMemberUsers"), ["requestors"]),
        (lambda p: p["expiration"].update(duration="P30D"), ["expiresAfter"]),
        (lambda p: p["reviewSettings"].update(isEnabled=False), ["review"]),
        (
            lambda p: p["requestorSettings"].update(allowCustomAssignmentSchedule=True),
            ["requestorSettings"],
        ),
        (
            lambda p: p["specificAllowedTargets"].append(
                {"@odata.type": "#microsoft.graph.groupMembers"}
            ),
            ["requestors"],
        ),
    ],
)
def test_every_policy_setting_is_compared(tenant, repo, users, change, fields):
    apply(repo, users)
    change(next(iter(tenant.policies.values())))
    assert [c.get("fields") for c in state(repo).changes] == [fields]


def test_a_new_name_and_a_role_taken_out_are_planned(tenant, repo, users):
    apply(repo, users)
    agent = repo.access_packages["service-desk-agent"]
    agent["displayName"] = "Service desk agents"
    agent["roles"] = agent["roles"][:1]
    found = state(repo)
    assert [packages.summary(c) for c in found.changes] == [
        "update service-desk-agent: displayName",
        "remove-role service-desk-agent: service-desk-scim Agent",
    ]
    apply(repo, users, found)
    assert state(repo).changes == []


def test_an_incompatibility_taken_out_is_removed(tenant, repo, users):
    apply(repo, users)
    repo.access_packages["service-desk-agent"].pop("incompatibleWith")
    repo.access_packages["service-desk-administrator"].pop("incompatibleWith")
    found = state(repo)
    assert [c["action"] for c in found.changes] == ["remove-incompatible"] * 2
    apply(repo, users, found)
    assert tenant.excludes == {"pkg-1": set(), "pkg-2": set()}


def holding(tenant, package, user, kind="assignments", state="delivered"):
    """Someone who holds a package, or who asked for it, as Graph lists them."""
    found = tenant.assignments if kind == "assignments" else tenant.requests
    ref = tenant.new_id(kind)
    side = "target" if kind == "assignments" else "requestor"
    found[ref] = {
        "id": ref,
        "state": state,
        "requestType": "userAdd",
        "accessPackage": {"id": package},
        side: {"objectId": user},
    }
    return ref


def test_a_package_no_file_gives_the_tenant_is_deleted_once_empty(tenant, repo, users):
    apply(repo, users)
    for package in repo.access_packages.values():
        package["environments"] = []
    holding(tenant, "pkg-2", users["test1"])
    with pytest.raises(PackageError, match="service-desk-agent: no file gives this tenant the"):
        state(repo)
    tenant.assignments.clear()
    assert [packages.summary(c) for c in state(repo).changes] == [
        "remove-incompatible service-desk-administrator: service-desk-agent",
        "remove-incompatible service-desk-agent: service-desk-administrator",
        "delete-policy service-desk-administrator",
        "delete-policy service-desk-agent",
        "delete service-desk-administrator",
        "delete service-desk-agent",
    ]
    apply(repo, users)
    assert tenant.packages == {} and tenant.policies == {}
    assert state(repo).changes == []


def test_a_package_closes_while_an_application_in_it_is_retiring(tenant, repo, users):
    apply(repo, users)
    held = holding(tenant, "pkg-2", users["test1"])
    holding(tenant, "pkg-2", users["test2"], "assignmentRequests", "pendingApproval")
    repo.applications["service-desk"]["lifecycle"] = "retiring"
    assert [packages.summary(c) for c in state(repo).changes] == [
        "update-policy service-desk-administrator: requestorSettings",
        "update-policy service-desk-agent: requestorSettings",
        "cancel-request service-desk-agent: test2",
        "end-assignment service-desk-agent: test1",
    ]
    apply(repo, users)
    closed = [b for m, p, b in tenant.writes if m == "PUT"][-1]
    assert closed["requestorSettings"]["enableTargetsToSelfAddAccess"] is False
    assert (
        "POST",
        f"{EM}/assignmentRequests",
        {"requestType": "adminRemove", "assignment": {"id": held}},
    ) in tenant.writes
    assert state(repo).changes == []
    agent = packages.wanted(repo, "dev")["service-desk-agent"]
    assert packages.describe("service-desk-agent", agent).endswith(
        "; closed, with nobody holding it, because an application in it is retiring"
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            lambda t: t.packages.update(
                x={"id": "x", "displayName": "Other", "description": "By hand"}
            ),
            "a package the pipeline did not make",
        ),
        (
            lambda t: t.resources.append(
                {"id": "g", "originId": "group-1", "originSystem": "AadGroup"}
            ),
            "something other than the pipeline's applications",
        ),
        (
            lambda t: t.policies.update(
                extra={"id": "extra", "displayName": "x", "accessPackage": {"id": "pkg-1"}}
            ),
            "has more than one policy",
        ),
        (
            lambda t: t.excludes["pkg-1"].add("elsewhere"),
            "excludes a package the pipeline does not manage",
        ),
        (
            lambda t: t.scopes["pkg-1"].update(
                x={
                    "id": "x",
                    "role": {"originId": "r", "originSystem": "AadApplication"},
                    "scope": {},
                }
            ),
            "holds a role the pipeline does not manage",
        ),
    ],
)
def test_what_the_pipeline_does_not_manage_stops_the_plan(tenant, repo, users, change, reason):
    apply(repo, users)
    change(tenant)
    with pytest.raises(PackageError, match=reason):
        state(repo)


def test_an_application_missing_from_the_catalog_stops_the_plan(tenant, repo):
    tenant.resources.pop()
    with pytest.raises(PackageError, match="an administrator must add service-desk-scim"):
        state(repo)


def test_a_role_the_catalog_does_not_have_yet_stops_the_plan(tenant, repo):
    tenant.resources[1]["roles"].pop()
    with pytest.raises(PackageError, match="does not have service-desk-scim's Administrator role"):
        state(repo)


@pytest.mark.parametrize(
    "unreadable", ["resources", "accessPackages?", "assignmentPolicies", "incompatible"]
)
def test_a_list_that_cannot_be_read_stops_the_plan(tenant, repo, users, unreadable):
    apply(repo, users)
    tenant.fail = unreadable
    with pytest.raises(PackageError, match="so the plan is incomplete"):
        state(repo)


def test_a_refused_write_stops_at_once_and_is_recorded(tenant, repo, users):
    tenant.refuse = "resourceRoleScopes"
    recorded = []
    with pytest.raises(PackageError, match="Entra refused to add-role .* \\(HTTP 403\\)"):
        packages.apply("token", state(repo), users, recorded.append, NOW)
    assert [r["status"] for r in recorded] == [201, 201, 403]


def test_a_write_without_a_whole_answer_is_recorded_as_unknown(tenant, repo, users):
    tenant.drop = "assignmentPolicies"
    recorded = []
    with pytest.raises(PackageError, match="may or may not have happened"):
        packages.apply("token", state(repo), users, recorded.append, NOW)
    assert recorded[-1]["status"] == "unknown"


def test_an_approval_covers_the_settings_and_the_packages(tenant, repo, users):
    first = state(repo).digest
    assert state(repo).digest == first
    repo.access_packages["service-desk-agent"]["approvers"] = ["test2"]
    assert state(repo).digest != first


def test_the_log_names_no_ids(tenant, repo, users):
    found = state(repo)
    text = " ".join(packages.summary(c) for c in found.changes) + json.dumps(found.changes)
    assert not any(value in text for value in users.values())
