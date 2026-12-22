"""The AI agent's objects in Agent ID, from Phase 10, against a fake tenant shaped as Microsoft's
Graph reference shows. Nothing here signs in."""

from datetime import UTC, date, datetime

import pytest

from entra_iac import agents, packages, repository
from entra_iac.agents import AgentError
from entra_iac.synchronization import GraphError

TODAY = date(2027, 1, 10)
AGENT_CLIENT = "00000000-0000-0000-0000-0000000000a6"
PREFIX = "repo:owner@1/repository@2"
TRUST = agents.credential(PREFIX, "dev", "ai-agent")


class Tenant:
    """Keeps what is made, and answers the calls agents.py makes."""

    def __init__(self) -> None:
        self.blueprints: list[dict] = []
        self.principals: dict[str, str] = {}  # The blueprint's app ID -> the principal's ID
        self.identities: list[dict] = []
        self.assignments: list[dict] = []  # Roles given to any principal, on any resource
        self.calls: list[tuple] = []
        self.refuse: set[str] = set()  # Writes to refuse, by method
        self.count = 0

    def new(self, kind: str) -> str:
        self.count += 1
        return f"{kind}-{self.count}"

    def blueprint(self, **changed) -> dict:
        item = {
            "id": self.new("blueprint"),
            "appId": self.new("app"),
            "displayName": "ai-agent",
            "passwordCredentials": [],
            "keyCredentials": [],
            "owners": [AGENT_CLIENT],
            "credentials": [],
            **changed,
        }
        self.blueprints.append(item)
        return item

    def identity(self, blueprint: dict, **changed) -> dict:
        item = {
            "id": self.new("identity"),
            "appId": self.new("agent-app"),
            "accountEnabled": True,
            "agentIdentityBlueprintId": blueprint["appId"],
            "sponsors": ["u-admin"],
            **changed,
        }
        self.identities.append(item)
        return item

    def find(self, collection: list[dict], item: str) -> dict:
        return next(i for i in collection if i["id"] == item)

    def __call__(self, method: str, path: str, body: dict | None = None) -> dict:
        self.calls.append((method, path, body))
        if method in self.refuse:
            raise GraphError(403)
        parts = path.split("?")[0].split("/")
        if path.startswith(agents.BLUEPRINTS):
            if method == "POST":
                sponsor = body["sponsors@odata.bind"][0].rsplit("/", 1)[1]
                made = self.blueprint(displayName=body["displayName"], sponsor=sponsor)
                return {"id": made["id"], "appId": made["appId"]}
            name = path.split("%20eq%20'")[1].split("'")[0]
            return {"value": [b for b in self.blueprints if b["displayName"] == name]}
        if parts[0] == "applications":
            blueprint = self.find(self.blueprints, parts[1])
            if parts[2] == "owners":
                kind = "#microsoft.graph.servicePrincipal"
                return {"value": [{"@odata.type": kind, "appId": o} for o in blueprint["owners"]]}
            if method == "POST":
                blueprint["credentials"].append(body)
                return {"id": self.new("credential"), **body}
            return {"value": blueprint["credentials"]}
        if path == agents.PRINCIPALS:
            self.principals[body["appId"]] = self.new("principal")
            return {"id": self.principals[body["appId"]]}
        if path.startswith("servicePrincipals(appId="):
            app = path.split("'")[1]
            if app not in self.principals:
                raise GraphError(404)
            return {"id": self.principals[app]}
        if path.startswith(agents.IDENTITIES):
            if method == "POST":
                blueprint = next(
                    b for b in self.blueprints if b["appId"] == body["agentIdentityBlueprintId"]
                )
                sponsor = body["sponsors@odata.bind"][0].rsplit("/", 1)[1]
                return {"id": self.identity(blueprint, sponsors=[sponsor])["id"]}
            return {"value": self.identities}
        if parts[-1] == "appRoleAssignments":
            return {"value": [a for a in self.assignments if a["principalId"] == parts[1]]}
        if "appRoleAssignedTo" in parts:
            if method == "DELETE":
                self.assignments = [a for a in self.assignments if a["id"] != parts[-1]]
                return {}
            self.assignments.append({"id": self.new("assignment"), **body})
            return self.assignments[-1]
        identity = self.find(self.identities, parts[1])
        if method == "PATCH":
            identity["accountEnabled"] = body["accountEnabled"]
            return {}
        if method == "POST":
            identity["sponsors"].append(body["@odata.id"].rsplit("/", 1)[1])
            return {}
        if method == "DELETE":
            identity["sponsors"].remove(parts[-2])
            return {}
        return {"value": [{"id": s} for s in identity["sponsors"]]}

    def writes(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path, _ in self.calls if method != "GET"]


@pytest.fixture
def repo(root):
    """The real files, with the agent in Dev, and Dev recording idac-agent and its accounts."""
    found, _ = repository.load(root)
    found.agents["ai-agent"]["environments"] = ["dev"]
    dev = found.environments["dev"]
    dev["clientIds"]["agent"] = AGENT_CLIENT
    dev["users"] = {"admin": "u-admin", "test1": "u-test1"}
    return found


def plan(tenant, repo, today=TODAY):
    return agents.read_state(tenant, repo, "dev", PREFIX, AGENT_CLIENT, today)


def apply(tenant, state):
    journal = []
    agents.apply(tenant, state, journal.append, datetime(2027, 1, 10, tzinfo=UTC))
    return journal


def test_a_new_agent_is_made_in_order_and_then_matches_its_file(repo):
    tenant = Tenant()
    state = plan(tenant, repo)
    assert [agents.summary(c) for c in state.changes] == [
        "create-blueprint ai-agent, sponsor admin",
        "create-principal ai-agent",
        "add-credential ai-agent: trusts the GitHub environment dev-run-ai-agent",
        "create-identity ai-agent, sponsor admin",
    ]
    journal = apply(tenant, state)
    assert [e["status"] for e in journal] == ["done"] * 4
    blueprint = tenant.blueprints[0]
    assert blueprint["sponsor"] == "u-admin"
    # Each object is made from the one before it.
    assert tenant.principals == {blueprint["appId"]: "principal-3"}
    assert tenant.identities[0]["agentIdentityBlueprintId"] == blueprint["appId"]
    trust = blueprint["credentials"][0]
    assert trust["subject"] == f"{PREFIX}:environment:dev-run-ai-agent"
    assert trust["audiences"] == ["api://AzureADTokenExchange"]
    assert trust["name"] == "github-dev-run-ai-agent"
    after = plan(tenant, repo)
    assert after.changes == []
    # verify names the IDs the agent signs in with, for the setup script and by hand.
    made = tenant.identities[0]["appId"]
    assert agents.describe("ai-agent", after.wanted["ai-agent"], after.found["ai-agent"]) == (
        f"ai-agent: on (active), sponsor admin, blueprint {blueprint['appId']}, "
        f"agent identity {made}"
    )


def test_from_its_expiry_date_the_agent_identity_is_turned_off(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    expired = plan(tenant, repo, today=date(2027, 4, 30))
    assert [agents.summary(c) for c in expired.changes] == [
        "disable ai-agent: expired on 2027-04-30"
    ]
    apply(tenant, expired)
    made = tenant.identities[0]
    assert tenant.writes()[-1] == (
        "PATCH",
        f"servicePrincipals/{made['id']}/microsoft.graph.agentIdentity",
    )
    assert made["accountEnabled"] is False
    # Moving the date on turns it back on.
    repo.agents["ai-agent"]["expires"] = "2027-05-31"
    again = plan(tenant, repo, today=date(2027, 4, 30))
    assert [agents.summary(c) for c in again.changes] == ["enable ai-agent: active"]


def test_retiring_turns_the_agent_identity_off(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    repo.agents["ai-agent"]["lifecycle"] = "retiring"
    assert [agents.summary(c) for c in plan(tenant, repo).changes] == ["disable ai-agent: retiring"]


def test_an_agent_that_expired_before_it_was_made_is_not_made(repo):
    state = plan(Tenant(), repo, today=date(2027, 5, 1))
    assert state.changes == []
    assert agents.describe("ai-agent", state.wanted["ai-agent"], state.found["ai-agent"]) == (
        "ai-agent: not made (expired on 2027-04-30)"
    )


def test_a_new_sponsor_is_added_before_the_old_one_is_removed(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    repo.agents["ai-agent"]["sponsor"] = "test1"
    state = plan(tenant, repo)
    assert [agents.summary(c) for c in state.changes] == [
        "add-sponsor ai-agent: test1",
        "remove-sponsor ai-agent: admin",
    ]
    apply(tenant, state)
    made = tenant.identities[0]
    assert made["sponsors"] == ["u-test1"]
    assert tenant.writes()[-1] == (
        "DELETE",
        f"servicePrincipals/{made['id']}/microsoft.graph.agentIdentity/sponsors/u-admin/$ref",
    )
    assert plan(tenant, repo).changes == []


def test_a_sponsor_added_by_hand_is_removed_and_named_only_by_its_id(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    tenant.identities[0]["sponsors"].append("u-someone")
    state = plan(tenant, repo)
    assert [agents.summary(c) for c in state.changes] == ["remove-sponsor ai-agent: ?"]
    assert state.changes[0]["id"] == "u-someone"


def test_what_is_still_missing_is_made_again(repo):
    tenant = Tenant()
    tenant.blueprint()
    assert [c["action"] for c in plan(tenant, repo).changes] == [
        "create-principal",
        "add-credential",
        "create-identity",
    ]


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (lambda t: t.blueprint(owners=["someone-else"]), "not owned by idac-agent alone"),
        (lambda t: t.blueprint(owners=[AGENT_CLIENT, "someone-else"]), "not owned by idac-agent"),
        (lambda t: t.blueprint(owners=[]), "not owned by idac-agent alone"),
        (lambda t: [t.blueprint(), t.blueprint()], "more than one blueprint has this name"),
        (lambda t: t.blueprint(passwordCredentials=[{"keyId": "k"}]), "a secret or certificate"),
        (
            lambda t: t.blueprint(credentials=[{**TRUST, "subject": "repo:other:environment:x"}]),
            "trusts something other than the GitHub environment",
        ),
        (
            lambda t: t.blueprint(credentials=[TRUST, {**TRUST, "issuer": "https://other"}]),
            "trusts something other than",
        ),
        (lambda t: [t.identity(b := t.blueprint()), t.identity(b)], "more than one agent identity"),
    ],
)
def test_the_plan_stops_at_anything_the_pipeline_did_not_make(repo, setup, reason):
    tenant = Tenant()
    setup(tenant)
    with pytest.raises(AgentError, match=reason):
        plan(tenant, repo)


def test_another_blueprints_agent_identity_is_left_alone(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    tenant.identity({"appId": "someone-elses-blueprint"}, accountEnabled=False, sponsors=[])
    assert plan(tenant, repo).changes == []


def test_a_refused_write_is_recorded_and_stops_the_run(repo):
    tenant = Tenant()
    state = plan(tenant, repo)
    tenant.refuse = {"POST"}
    journal = []
    with pytest.raises(AgentError, match="Entra refused to create-blueprint ai-agent"):
        agents.apply(tenant, state, journal.append, datetime(2027, 1, 10, tzinfo=UTC))
    assert [(e["action"], e["status"]) for e in journal] == [("create-blueprint", 403)]


def test_a_tenant_the_agent_does_not_list_reads_nothing(repo):
    tenant = Tenant()
    assert agents.read_state(tenant, repo, "test", PREFIX, AGENT_CLIENT, TODAY).changes == []
    assert tenant.calls == []
    assert not agents.has_agent(repo, "test") and agents.has_agent(repo, "dev")


def test_the_digest_covers_the_objects_the_changes_go_to(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    repo.agents["ai-agent"]["sponsor"] = "test1"
    first = plan(tenant, repo)
    # The same change to another agent identity is another approval.
    tenant.identities[0]["id"] = "identity-other"
    assert plan(tenant, repo).digest != first.digest


# The test tool's role, which idac-consent gives the agent identity

TOOL = "tool-enterprise"
ROLE = packages.role_id("agent-tool", "Tools.Use")


def grants(tenant, repo, resource=TOOL):
    return agents.grant_state(tenant, repo, "dev", AGENT_CLIENT, resource, TODAY)


def made(repo):
    tenant = Tenant()
    apply(tenant, plan(tenant, repo))
    return tenant, tenant.identities[0]["id"]


def test_an_active_agent_is_given_the_tools_role_once(repo):
    tenant, identity = made(repo)
    state = grants(tenant, repo)
    assert [agents.summary(c) for c in state.changes] == ["grant ai-agent: Tools.Use"]
    journal = []
    agents.apply_grants(tenant, state, journal.append, datetime(2027, 1, 10, tzinfo=UTC))
    assert tenant.writes()[-1] == ("POST", f"servicePrincipals/{TOOL}/appRoleAssignedTo")
    assert tenant.assignments == [
        {
            "id": tenant.assignments[0]["id"],
            "principalId": identity,
            "resourceId": TOOL,
            "appRoleId": ROLE,
        }
    ]
    assert journal[0]["status"] == "done"
    assert grants(tenant, repo).changes == []


def test_a_retiring_agent_loses_every_role_it_holds(repo):
    tenant, identity = made(repo)
    agents.apply_grants(tenant, grants(tenant, repo), [].append, datetime.now(UTC))
    tenant.assignments.append(
        {"id": "by-hand", "principalId": identity, "resourceId": "graph", "appRoleId": "r"}
    )
    # An active one keeps the tool's role, and loses one the pipeline did not give.
    assert [agents.summary(c) for c in grants(tenant, repo).changes] == [
        "revoke ai-agent: a role the pipeline did not give"
    ]
    repo.agents["ai-agent"]["lifecycle"] = "retiring"
    state = grants(tenant, repo)
    assert [agents.summary(c) for c in state.changes] == [
        "revoke ai-agent: Tools.Use",
        "revoke ai-agent: a role the pipeline did not give",
    ]
    agents.apply_grants(tenant, state, [].append, datetime.now(UTC))
    assert tenant.assignments == []
    assert ("DELETE", "servicePrincipals/graph/appRoleAssignedTo/by-hand") in tenant.writes()


def test_an_agent_identity_this_release_makes_is_given_the_role_once_it_is_there(repo):
    tenant = Tenant()
    planned = grants(tenant, repo)
    # The plan sees no agent identity: the agent job makes it, before the consent job runs.
    assert [c["action"] for c in planned.changes] == ["grant"]
    assert planned.bound() == {"agent:ai-agent": f"/{TOOL}"}
    with pytest.raises(AgentError, match="not there yet"):
        agents.apply_grants(tenant, planned, [].append, datetime.now(UTC))
    apply(tenant, plan(tenant, repo))
    now = grants(tenant, repo)
    # The approval covers the agent identity found now, as it does a new application.
    assert now.digest(planned.bound()) == planned.digest()
    assert now.digest() != planned.digest()
    # But not another tool.
    other = grants(tenant, repo, resource="another")
    assert other.digest(planned.bound()) != planned.digest()


def test_an_agent_that_expired_before_it_was_made_is_given_nothing(repo):
    assert (
        agents.grant_state(Tenant(), repo, "dev", AGENT_CLIENT, TOOL, date(2027, 5, 1)).changes
        == []
    )
