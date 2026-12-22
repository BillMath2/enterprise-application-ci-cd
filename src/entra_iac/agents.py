"""AI agents, from Phase 10, each with its own identity in Microsoft Entra Agent ID.

For each agent a tenant has, the pipeline keeps four things in that tenant:

- a blueprint, which is an application in Entra, named after the agent's key;
- the blueprint's principal;
- one federated credential on the blueprint, which trusts the GitHub environment the agent runs
  from, so there is no secret;
- one agent identity, made from the blueprint, with the agent's sponsor.

The agent identity is turned off once the agent's file says it has expired, or that it is
retiring or retired, and on again if the file says so. Deleting an agent needs wider permissions
than idac-agent holds, so an administrator does it.

idac-agent makes and changes these in the release's agent job. Entra makes it the owner of the
blueprint it creates, and a blueprint with any other owner stops the run: the pipeline never
takes over one it did not make. The plan and verify read them as idac-read. A tenant that no
agent file lists is never read, and none lists one until Phase 10's tenant work starts.

The blueprint keeps the sponsor it was made with. Changing a blueprint's sponsor needs
Application.ReadWrite.All, which nothing here holds, so the agent identity's sponsor is the one
the pipeline keeps in step with the file.

The agent may call the test tool only with the tool's role, which idac-consent gives the agent
identity in the release's consent job, after the agent job. A retiring or retired agent holds
no role at all, so that every grant it holds is revoked.

Logs are public, so every message here names keys and account names such as admin, never a
person.
"""

from __future__ import annotations

import http.client
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from entra_iac import packages, plan_rules, signin, synchronization
from entra_iac.repository import Repository

GRAPH = "https://graph.microsoft.com/v1.0"
GITHUB = "https://token.actions.githubusercontent.com"
BLUEPRINTS = "applications/microsoft.graph.agentIdentityBlueprint"
PRINCIPALS = "servicePrincipals/microsoft.graph.agentIdentityBlueprintPrincipal"
IDENTITIES = "servicePrincipals/microsoft.graph.agentIdentity"
OTHER = "?"  # A sponsor the environment file does not name.

listed = synchronization.listed


class AgentError(RuntimeError):
    """A reason to stop. The text is printed, so it must be safe to publish."""


def run_environment(environment: str, key: str) -> str:
    """The GitHub environment the agent runs from. Its blueprint trusts that one only."""
    return f"{environment}-run-{key}"


def has_agent(repo: Repository, environment: str) -> bool:
    return any(environment in agent["environments"] for agent in repo.agents.values())


def wanted(repo: Repository, environment: str, today: date) -> dict[str, dict]:
    """Each agent this tenant has: its sponsor by account name, and whether it should be on."""
    result = {}
    for key, agent in sorted(repo.agents.items()):
        if environment not in agent["environments"]:
            continue
        if agent["lifecycle"] != "active":
            why = agent["lifecycle"]
        elif today >= date.fromisoformat(agent["expires"]):
            why = f"expired on {agent['expires']}"
        else:
            why = None
        result[key] = {"sponsor": agent["sponsor"], "on": why is None, "why": why or "active"}
    return result


def credential(prefix: str, environment: str, key: str) -> dict:
    """The one trust a blueprint has. prefix is how GitHub names this repository in a token."""
    return {
        "issuer": GITHUB,
        "subject": f"{prefix}:environment:{run_environment(environment, key)}",
        "audiences": [signin.AUDIENCE],
    }


@dataclass(frozen=True)
class Found:
    """What a tenant holds for one agent. Each part is None, or empty, until it is made."""

    blueprint: dict | None  # Its object ID and app ID
    principal: str | None  # Its object ID
    credentials: tuple[dict, ...]
    identity: dict | None  # Its object ID, and whether it is on
    sponsors: tuple[str, ...]  # The agent identity's sponsors, by object ID


NOTHING = Found(None, None, (), None, ())


def optional(ask: synchronization.Ask, path: str) -> dict | None:
    try:
        return ask("GET", path, None)
    except synchronization.GraphError as error:
        if error.status == 404:
            return None
        raise


def blueprint_of(ask: synchronization.Ask, key: str, agent_client: str) -> dict | None:
    """The agent's blueprint, made by idac-agent alone, or None until it is made."""
    name = urllib.parse.quote(f"displayName eq '{key}'", safe="'")
    select = "id,appId,passwordCredentials,keyCredentials"
    named = listed(ask, f"{BLUEPRINTS}?$filter={name}&$select={select}")
    if not named:
        return None
    if len(named) > 1:
        raise AgentError(
            f"{key}: more than one blueprint has this name. An administrator must "
            "delete the ones the pipeline did not make"
        )
    blueprint = named[0]
    owners = listed(ask, f"applications/{blueprint['id']}/owners")
    if [owner.get("appId") for owner in owners] != [agent_client]:
        raise AgentError(
            f"{key}: a blueprint with this name is not owned by idac-agent alone. "
            "An administrator must delete it, or remove its other owners"
        )
    return blueprint


def identity_of(ask: synchronization.Ask, key: str, blueprint: dict) -> dict | None:
    """The one agent identity made from the blueprint, or None until it is made."""
    select = "id,appId,accountEnabled,agentIdentityBlueprintId"
    made = [
        item
        for item in listed(ask, f"{IDENTITIES}?$select={select}")
        if item.get("agentIdentityBlueprintId") == blueprint["appId"]
    ]
    if len(made) > 1:
        raise AgentError(
            f"{key}: its blueprint has more than one agent identity. An "
            "administrator must delete the ones the pipeline did not make"
        )
    return made[0] if made else None


def read(ask: synchronization.Ask, key: str, agent_client: str) -> Found:
    """Everything one agent has in this tenant. A refused read stops the run, because it is not
    an object that is missing."""
    blueprint = blueprint_of(ask, key, agent_client)
    if blueprint is None:
        return NOTHING
    if blueprint.get("passwordCredentials") or blueprint.get("keyCredentials"):
        raise AgentError(
            f"{key}: the blueprint has a secret or certificate. An administrator must remove it"
        )
    credentials = listed(ask, f"applications/{blueprint['id']}/federatedIdentityCredentials")
    principal = optional(
        ask,
        f"servicePrincipals(appId='{blueprint['appId']}')/"
        "microsoft.graph.agentIdentityBlueprintPrincipal?$select=id",
    )
    identity = identity_of(ask, key, blueprint)
    sponsors: tuple[str, ...] = ()
    if identity:
        path = (
            f"servicePrincipals/{identity['id']}/microsoft.graph.agentIdentity/sponsors?$select=id"
        )
        sponsors = tuple(sorted(item["id"] for item in listed(ask, path)))
    return Found(
        {"id": blueprint["id"], "appId": blueprint["appId"]},
        principal["id"] if principal else None,
        tuple({k: c.get(k) for k in ("issuer", "subject", "audiences")} for c in credentials),
        {
            "id": identity["id"],
            "appId": identity.get("appId"),
            "on": identity.get("accountEnabled") is True,
        }
        if identity
        else None,
        sponsors,
    )


def changes(key: str, want: dict, found: Found, trust: dict, users: dict[str, str]) -> list[dict]:
    """What to change so that the tenant matches the agent's file, in the order to make the
    changes: each object needs the one before it, and a new sponsor is added before the old one
    is removed, so that the agent identity always has one. users gives each account name's
    object ID, from the environment file."""
    names = {object_id: name for name, object_id in users.items()}
    sponsor = users[want["sponsor"]]  # CI makes sure the environment file records it.
    if found.blueprint is None:
        if not want["on"]:
            return []  # Nothing to make, and nothing to turn off.
        return [
            {"action": "create-blueprint", "key": key, "sponsor": want["sponsor"], "id": sponsor},
            {"action": "create-principal", "key": key},
            {"action": "add-credential", "key": key, "credential": trust},
            {"action": "create-identity", "key": key, "sponsor": want["sponsor"], "id": sponsor},
        ]
    if any(found_trust != trust for found_trust in found.credentials):
        raise AgentError(
            f"{key}: the blueprint trusts something other than the GitHub "
            "environment the agent runs from. An administrator must remove it"
        )
    todo = []
    if found.principal is None:
        todo.append({"action": "create-principal", "key": key})
    if not found.credentials:
        todo.append({"action": "add-credential", "key": key, "credential": trust})
    if found.identity is None:
        if want["on"]:
            todo.append(
                {"action": "create-identity", "key": key, "sponsor": want["sponsor"], "id": sponsor}
            )
        return todo
    if sponsor not in found.sponsors:
        todo.append({"action": "add-sponsor", "key": key, "who": want["sponsor"], "id": sponsor})
    for other in found.sponsors:
        if other != sponsor:
            who = names.get(other, OTHER)
            todo.append({"action": "remove-sponsor", "key": key, "who": who, "id": other})
    if found.identity["on"] != want["on"]:
        action = "enable" if want["on"] else "disable"
        todo.append({"action": action, "key": key, "why": want["why"]})
    return todo


def summary(change: dict) -> str:
    action, key = change["action"], change["key"]
    if action in ("create-blueprint", "create-identity"):
        return f"{action} {key}, sponsor {change['sponsor']}"
    if action == "add-credential":
        environment = change["credential"]["subject"].rsplit(":environment:", 1)[-1]
        return f"{action} {key}: trusts the GitHub environment {environment}"
    if action in ("add-sponsor", "remove-sponsor"):
        return f"{action} {key}: {change['who']}"
    if action in ("enable", "disable"):
        return f"{action} {key}: {change['why']}"
    if action in ("grant", "revoke"):
        return f"{action} {key}: {change['role']}"
    return f"{action} {key}"


def describe(key: str, want: dict, found: Found) -> str:
    """One line for verify's summary."""
    if found.identity is None:
        return f"{key}: not made ({want['why']})"
    state = "on" if found.identity["on"] else "off"
    # The IDs are what the agent signs in with, and what the setup script gives the test tool.
    ids = f"blueprint {found.blueprint['appId']}, agent identity {found.identity['appId']}"
    return f"{key}: {state} ({want['why']}), sponsor {want['sponsor']}, {ids}"


@dataclass(frozen=True)
class State:
    """Everything a plan, the agent job, and verify need to know about agents."""

    wanted: dict[str, dict]
    found: dict[str, Found]
    changes: list[dict]

    def bound(self) -> dict[str, dict]:
        """The objects each agent's changes go to. One this release makes has none yet."""
        return {
            key: {
                "blueprint": (self.found[key].blueprint or {}).get("id", ""),
                "identity": (self.found[key].identity or {}).get("id", ""),
            }
            for key in sorted({c["key"] for c in self.changes})
        }

    @property
    def digest(self) -> str:
        """What an approval covers: each change, and the objects it goes to."""
        return plan_rules.digest({"changes": self.changes, "objects": self.bound()})


def read_state(
    ask: synchronization.Ask,
    repo: Repository,
    environment: str,
    prefix: str,
    agent_client: str,
    today: date,
) -> State:
    """Read and plan every agent this tenant has. Any failed read stops the run."""
    users = repo.environments[environment].get("users", {})
    wanted_now = wanted(repo, environment, today)
    found, todo = {}, []
    for key, want in wanted_now.items():
        found[key] = read(ask, key, agent_client)
        todo += changes(key, want, found[key], credential(prefix, environment, key), users)
    return State(wanted_now, found, todo)


def sender(
    ask: synchronization.Ask, record: Callable[[dict], None], now: datetime
) -> Callable[[dict, str, str, dict | None], dict]:
    """Sends one planned change, recording the request and what Entra answered. A refused
    request stops the run at once. Nothing is tried again, because a write that timed out may
    still have happened; the next plan shows what remains."""

    def done(change: dict, method: str, path: str, body: dict | None) -> dict:
        entry = {**change, "at": now.isoformat()}
        try:
            answer = ask(method, path, body)
        except synchronization.GraphError as error:
            record({**entry, "status": error.status})
            raise AgentError(f"Entra refused to {summary(change)} ({error})") from None
        except (OSError, http.client.HTTPException):
            record({**entry, "status": "unknown"})
            raise AgentError(
                f"no answer came to {summary(change)}, so it may or may not have happened. "
                "The next plan shows what remains"
            ) from None
        record({**entry, "status": "done"})
        return answer

    return done


def apply(
    ask: synchronization.Ask, state: State, record: Callable[[dict], None], now: datetime
) -> None:
    """Make every change in the plan, as idac-agent."""
    made = {
        key: {
            "blueprint": (found.blueprint or {}).get("id"),
            "app": (found.blueprint or {}).get("appId"),
            "identity": (found.identity or {}).get("id"),
        }
        for key, found in state.found.items()
    }
    done = sender(ask, record, now)

    for change in state.changes:
        action, ids = change["action"], made[change["key"]]
        identity = f"servicePrincipals/{ids['identity']}/microsoft.graph.agentIdentity"
        if action == "create-blueprint":
            body = {
                "displayName": change["key"],
                "sponsors@odata.bind": [f"{GRAPH}/users/{change['id']}"],
            }
            answer = done(change, "POST", BLUEPRINTS, body)
            ids.update(blueprint=answer["id"], app=answer["appId"])
        elif action == "create-principal":
            done(change, "POST", PRINCIPALS, {"appId": ids["app"]})
        elif action == "add-credential":
            environment = change["credential"]["subject"].rsplit(":environment:", 1)[-1]
            body = {
                "name": f"github-{environment}",
                "description": f"GitHub jobs that use the {environment} environment",
                **change["credential"],
            }
            done(
                change,
                "POST",
                f"applications/{ids['blueprint']}/federatedIdentityCredentials",
                body,
            )
        elif action == "create-identity":
            body = {
                "displayName": change["key"],
                "agentIdentityBlueprintId": ids["app"],
                "sponsors@odata.bind": [f"{GRAPH}/users/{change['id']}"],
            }
            ids["identity"] = done(change, "POST", IDENTITIES, body)["id"]
        elif action == "add-sponsor":
            body = {"@odata.id": f"{GRAPH}/directoryObjects/{change['id']}"}
            done(change, "POST", f"{identity}/sponsors/$ref", body)
        elif action == "remove-sponsor":
            done(change, "DELETE", f"{identity}/sponsors/{change['id']}/$ref", None)
        else:  # enable or disable
            done(change, "PATCH", identity, {"accountEnabled": action == "enable"})


# The test tool's role, which idac-consent gives each agent identity.


@dataclass(frozen=True)
class Grants:
    """Each agent identity's roles on applications, as the consent job sees them."""

    identities: dict[str, str | None]  # Each agent identity's object ID, or None until it is made
    resource: str | None  # The tool's enterprise application, or None until it is made
    role: str  # The ID of the tool's role
    changes: list[dict]

    def bound(self, planned: dict | None = None) -> dict[str, str]:
        """The agent identity and the tool's enterprise application each agent's changes go to,
        under "agent:<key>". One this release makes after the plan is written as "", and given
        planned, what the plan recorded, the approval covers whichever object is found now."""
        found = {}
        for key in sorted({c["key"] for c in self.changes}):
            ids = [self.identities.get(key) or "", self.resource or ""]
            was = (planned or {}).get(f"agent:{key}", "").split("/")
            if len(was) == len(ids):  # Anything else cannot match, and the digest differs.
                ids = ["" if old == "" else new for old, new in zip(was, ids, strict=True)]
            found[f"agent:{key}"] = "/".join(ids)
        return found

    def digest(self, planned: dict | None = None) -> str:
        return plan_rules.digest({"changes": self.changes, "objects": self.bound(planned)})


def grant_state(
    ask: synchronization.Ask,
    repo: Repository,
    environment: str,
    agent_client: str,
    resource: str | None,
    today: date,
) -> Grants:
    """What to give and take away, so that each active agent's identity holds the tool's role and
    nothing else, and a retiring or retired one holds nothing. resource is the tool's enterprise
    application, or None if this release makes it."""
    catalogue = repo.policies["agent-tools"]
    role = packages.role_id(catalogue["application"], catalogue["role"])
    identities: dict[str, str | None] = {}
    todo = []
    for key, want in wanted(repo, environment, today).items():
        blueprint = blueprint_of(ask, key, agent_client)
        identity = identity_of(ask, key, blueprint) if blueprint else None
        identities[key] = identity["id"] if identity else None
        active = repo.agents[key]["lifecycle"] == "active"
        held = []
        if identity:
            path = f"servicePrincipals/{identity['id']}/appRoleAssignments"
            held = listed(ask, f"{path}?$select=id,resourceId,appRoleId")

        def the_role(item: dict) -> bool:
            return item["resourceId"] == resource and item["appRoleId"] == role

        # A new agent identity is made by the agent job, which runs before the consent job.
        if active and not any(the_role(h) for h in held) and (identity or want["on"]):
            todo.append({"action": "grant", "key": key, "role": catalogue["role"]})
        for item in held:
            if not (active and the_role(item)):
                name = catalogue["role"] if the_role(item) else "a role the pipeline did not give"
                todo.append(
                    {
                        "action": "revoke",
                        "key": key,
                        "role": name,
                        "assignment": item["id"],
                        "resource": item["resourceId"],
                    }
                )
    return Grants(identities, resource, role, todo)


def apply_grants(
    ask: synchronization.Ask, granted: Grants, record: Callable[[dict], None], now: datetime
) -> None:
    """Give and take away the planned roles, as idac-consent."""
    done = sender(ask, record, now)
    for change in granted.changes:
        if change["action"] == "revoke":
            path = (
                f"servicePrincipals/{change['resource']}/appRoleAssignedTo/{change['assignment']}"
            )
            done(change, "DELETE", path, None)
            continue
        identity = granted.identities.get(change["key"])
        if not identity or not granted.resource:
            raise AgentError(
                f"{change['key']}: the agent identity or the tool's enterprise application is not "
                "there yet, so the role cannot be given"
            )
        body = {"principalId": identity, "resourceId": granted.resource, "appRoleId": granted.role}
        done(change, "POST", f"servicePrincipals/{granted.resource}/appRoleAssignedTo", body)
