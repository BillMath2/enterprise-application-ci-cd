"""Microsoft Graph permissions granted to the applications the pipeline manages.

Three things are kept apart. What an application asks for is part of the application, and
Terraform sets it. What it has been granted is recorded on its enterprise application: an app
role assignment for each application permission, and one grant, consented for everyone, that
lists its delegated permissions. This module plans those grants and makes them.

The pipeline owns its applications' grants to Microsoft Graph. It grants what the files ask for
and revokes any other grant to Graph. It never manages a grant to another API, or consent that
one person gave for themselves: if it finds one, it stops, and an administrator decides.

Logs are public, so every message here names keys and permissions, never people.
"""

from __future__ import annotations

import http.client
import json
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from entra_iac import plan_rules, signin
from entra_iac.repository import Repository

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
APPLICATION, DELEGATED = "application", "delegated"


class GrantError(RuntimeError):
    """A reason to stop. The text is printed, so it must be safe to publish."""


def read_all(token: str, path: str, what: str) -> list[dict]:
    """Every page of a list. A list that could not be read is not an empty one, so stop."""
    url, found = f"{GRAPH}/{path}", []
    while url:
        status, body = signin.call("GET", url, token)
        if status != 200:
            raise GrantError(f"could not read {what} (HTTP {status}), so the plan is incomplete")
        page = json.loads(body)
        found += page["value"]
        url = page.get("@odata.nextLink")
    return found


@dataclass(frozen=True)
class Graph:
    """Microsoft Graph's own enterprise application in this tenant. Every grant points at it."""

    id: str
    roles: dict[str, str]  # Application permission name -> app role ID
    scopes: dict[str, str]  # Delegated permission name -> scope ID


def read_graph(token: str) -> Graph:
    path = f"servicePrincipals(appId='{GRAPH_APP_ID}')?$select=id,appRoles,oauth2PermissionScopes"
    status, body = signin.call("GET", f"{GRAPH}/{path}", token)
    if status != 200:
        raise GrantError(
            f"could not read Microsoft Graph's own permissions (HTTP {status}), "
            "so the plan is incomplete"
        )
    found = json.loads(body)
    return Graph(
        found["id"],
        {r["value"]: r["id"] for r in found["appRoles"]},
        {s["value"]: s["id"] for s in found["oauth2PermissionScopes"]},
    )


def id_problems(recorded: dict[str, dict], graph: Graph) -> list[str]:
    """Every ID in graph-permissions.json must be the one Microsoft Graph itself uses."""
    problems = []
    for name, ids in sorted(recorded.items()):
        for kind, real in ((APPLICATION, graph.roles), (DELEGATED, graph.scopes)):
            if kind in ids and real.get(name) != ids[kind]:
                problems.append(f"the recorded ID of {name} ({kind}) is not Microsoft Graph's")
    return problems


@dataclass(frozen=True)
class Target:
    """A managed application's enterprise application, which is what holds its grants."""

    enterprise_id: str
    client_id: str
    application_id: str

    @property
    def ids(self) -> str:
        return f"{self.application_id}/{self.enterprise_id}"


@dataclass(frozen=True)
class Found:
    """What one application has been granted now."""

    roles: dict[str, str] = field(default_factory=dict)  # Permission name -> assignment ID
    grant_id: str | None = None  # Its grant for everyone, which lists its delegated permissions
    scopes: frozenset[str] = frozenset()
    others: tuple[str, ...] = ()  # Grants the pipeline does not manage, described safely

    def present(self) -> set[tuple[str, str]]:
        return {(APPLICATION, r) for r in self.roles} | {(DELEGATED, s) for s in self.scopes}


NOTHING = Found()


def read_found(token: str, target: Target, graph: Graph) -> Found:
    role_names = {role_id: name for name, role_id in graph.roles.items()}
    roles, others = {}, []
    path = f"servicePrincipals/{target.enterprise_id}/appRoleAssignments"
    for item in read_all(token, f"{path}?$select=id,appRoleId,resourceId", "application grants"):
        name = role_names.get(item["appRoleId"]) if item["resourceId"] == graph.id else None
        if name is None:
            others.append("an application permission to another API")
        else:
            roles[name] = item["id"]
    grant_id, scopes = None, frozenset()
    where = urllib.parse.quote(f"clientId eq '{target.enterprise_id}'", safe="'")
    fields = "id,consentType,resourceId,scope"
    path = f"oauth2PermissionGrants?$filter={where}&$select={fields}"
    for item in read_all(token, path, "delegated grants"):
        if item["resourceId"] != graph.id:
            others.append("delegated permissions to another API")
        elif item["consentType"] != "AllPrincipals":
            others.append("delegated permissions that one person consented to")
        else:
            grant_id, scopes = item["id"], frozenset((item.get("scope") or "").split())
    return Found(roles, grant_id, scopes, tuple(others))


def wanted(repo: Repository) -> dict[str, set[tuple[str, str]]]:
    """What each active application's file asks for, as (type, permission) pairs. A retiring
    one, from Phase 9, wants none, so that each grant it holds is revoked."""
    return {
        key: {(p["type"], p["value"]) for p in app.get("graphPermissions", [])}
        if app["lifecycle"] == "active"
        else set()
        for key, app in repo.applications.items()
        if app["lifecycle"] in ("active", "retiring")
    }


def find_targets(token: str, applications: list[dict], keys: set[str]) -> dict[str, Target | None]:
    """Each key's enterprise application, or None if it has none yet."""
    targets: dict[str, Target | None] = {}
    for key in sorted(keys):
        matches = [a for a in applications if a.get("notes") == plan_rules.KEY_PREFIX + key]
        if len(matches) > 1:
            raise GrantError(f"{key}: more than one application has this key")
        if not matches:
            targets[key] = None  # It is made in this release.
            continue
        client = matches[0]["appId"]
        where = urllib.parse.quote(f"appId eq '{client}'", safe="'")
        found = read_all(
            token, f"servicePrincipals?$filter={where}&$select=id", f"the enterprise app of {key}"
        )
        targets[key] = Target(found[0]["id"], client, matches[0]["id"]) if found else None
    return targets


def change(key: str, action: str, kind: str, permission: str) -> dict:
    return {"key": key, "action": action, "type": kind, "permission": permission}


def plan(wanted_now: dict[str, set[tuple[str, str]]], found: dict[str, Found]) -> list[dict]:
    """The grants to make and to revoke, in a stable order, so that two equal plans match."""
    changes = []
    for key in sorted(wanted_now):
        present = found.get(key, NOTHING).present()
        changes += [change(key, "grant", k, p) for k, p in sorted(wanted_now[key] - present)]
        changes += [change(key, "revoke", k, p) for k, p in sorted(present - wanted_now[key])]
    return changes


def summary(item: dict) -> str:
    return f"{item['action']} {item['key']}: {item['permission']} ({item['type']})"


def digest(changes: list[dict], bound: dict[str, str]) -> str:
    return plan_rules.digest({"changes": changes, "targets": bound})


@dataclass(frozen=True)
class State:
    """Everything a plan, the consent job, and verify need to know about grants."""

    graph: Graph | None
    targets: dict[str, Target | None]
    found: dict[str, Found]
    changes: list[dict]

    def bound(self) -> dict[str, str]:
        """The application and enterprise application each changed key's grants go to. An
        application this release makes has none yet, which is written as ""."""
        keys = sorted({c["key"] for c in self.changes})
        return {key: t.ids if (t := self.targets.get(key)) else "" for key in keys}

    @property
    def digest(self) -> str:
        """What an approval covers: each change, and the objects it goes to."""
        return digest(self.changes, self.bound())


def read_state(token: str, repo: Repository, applications: list[dict]) -> State:
    """Read every grant of every managed application. Any failed read stops the run."""
    graph = read_graph(token)
    if problems := id_problems(repo.graph_permissions, graph):
        raise GrantError("; ".join(problems))
    wanted_now = wanted(repo)
    targets = find_targets(token, applications, set(wanted_now))
    found = {key: read_found(token, t, graph) if t else NOTHING for key, t in targets.items()}
    others = [f"{key}: {what}" for key, f in sorted(found.items()) for what in f.others]
    if others:
        raise GrantError(
            "an administrator must remove grants the pipeline does not manage: " + "; ".join(others)
        )
    return State(graph, targets, found, plan(wanted_now, found))


# A write that got no answer, because the connection failed or timed out. It may have happened.
UNKNOWN = 0


def write(token: str, method: str, path: str, body: dict | None, wanted_status: int) -> int:
    """Entra's answer: the wanted status, its negative for anything else, or UNKNOWN."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content_Type": "application/json"} if body is not None else {}
    try:
        status, _ = signin.call(method, f"{GRAPH}/{path}", token, data, **headers)
    except (OSError, http.client.HTTPException):
        # A timeout, a dropped connection, or an answer cut off part way, as IncompleteRead is.
        return UNKNOWN
    return status if status == wanted_status else -status


def apply(token: str, state: State, record: Callable[[dict], None]) -> None:
    """Make every change in the plan, recording each request and what Entra answered.

    A refused request stops the run at once. Nothing is tried again, because a write that
    timed out may still have happened; the next plan shows what remains.
    """
    graph = state.graph
    if graph is None:
        raise GrantError("Microsoft Graph's own permissions were not read")

    def done(items: list[dict], status: int) -> None:
        at = datetime.now(UTC).isoformat()
        for item in items:
            record({**item, "status": "unknown" if status == UNKNOWN else abs(status), "at": at})
        if status == UNKNOWN:
            raise GrantError(
                f"no answer came to {summary(items[0])}, so it may or may not have happened. "
                "The next plan shows what remains"
            )
        if status < 0:
            raise GrantError(f"Entra refused to {summary(items[0])} (HTTP {-status})")

    def target_of(key: str) -> Target:
        if (target := state.targets.get(key)) is None:
            raise GrantError(f"{key}: has no enterprise application to hold its grants")
        return target

    for item in (c for c in state.changes if c["type"] == APPLICATION):
        target = target_of(item["key"])
        path = f"servicePrincipals/{target.enterprise_id}/appRoleAssignments"
        if item["action"] == "grant":
            body = {
                "principalId": target.enterprise_id,
                "resourceId": graph.id,
                "appRoleId": graph.roles[item["permission"]],
            }
            done([item], write(token, "POST", path, body, 201))
        else:
            assignment = state.found[item["key"]].roles[item["permission"]]
            done([item], write(token, "DELETE", f"{path}/{assignment}", None, 204))

    # One grant lists all of an application's delegated permissions, so it is written once.
    for key in sorted({c["key"] for c in state.changes if c["type"] == DELEGATED}):
        items = [c for c in state.changes if c["key"] == key and c["type"] == DELEGATED]
        target, found = target_of(key), state.found.get(key, NOTHING)
        scopes = set(found.scopes)
        scopes -= {c["permission"] for c in items if c["action"] == "revoke"}
        scopes |= {c["permission"] for c in items if c["action"] == "grant"}
        scope = " ".join(sorted(scopes))
        if found.grant_id is None:
            body = {
                "clientId": target.enterprise_id,
                "consentType": "AllPrincipals",
                "resourceId": graph.id,
                "scope": scope,
            }
            status = write(token, "POST", "oauth2PermissionGrants", body, 201)
        elif scopes:
            path = f"oauth2PermissionGrants/{found.grant_id}"
            status = write(token, "PATCH", path, {"scope": scope}, 204)
        else:
            status = write(token, "DELETE", f"oauth2PermissionGrants/{found.grant_id}", None, 204)
        done(items, status)
