"""Access packages, from Phase 7, in the one catalog an administrator made for the pipeline.

Each package grants roles on applications the pipeline makes. Its one assignment policy says who
can ask for it, who approves, when access ends, and how often the people holding it are reviewed.
Some packages exclude each other, so that nobody holds both. This module reads what the catalog
holds, plans the changes, and makes them.

`idac-deploy` holds only the catalog's *Access package manager* role, which Graph documents for
every call made here. It cannot add an application to the catalog: an administrator does that.

The deploy job calls it, and plan and verify read with it, only in a tenant that a package file
lists, or whose environment file records a catalog. No file lists one until Phase 7's tenant work
starts.

From Phase 9, a package that grants a role on a retiring application closes: nobody can ask for
it, each pending request is cancelled, and each assignment ends. A package that no file gives the
tenant any more, such as one for a retired application, is deleted once it is empty.

Logs are public, so every message here names keys, roles, and account names such as test1, never
an object ID or a person.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.parse
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from entra_iac import plan_rules, signin
from entra_iac.repository import Repository

GRAPH = "https://graph.microsoft.com/v1.0"
EM = "identityGovernance/entitlementManagement"
APPLICATION = "AadApplication"
SINGLE_USER = "#microsoft.graph.singleUser"
# A package's description ends with its key, because display names are not unique.
MARKER = re.compile(r"\(idac:([a-z][a-z0-9-]{1,49})\)$")
# How the review frequency in a file is written in Graph.
EVERY = {
    "week": ("weekly", 1),
    "month": ("absoluteMonthly", 1),
    "quarter": ("absoluteMonthly", 3),
    "half-year": ("absoluteMonthly", 6),
    "year": ("absoluteMonthly", 12),
}
# A request not decided in a day is refused, each review is open for a day, and the first one
# starts an hour after the policy is made, so that all of them fit inside a 30-day trial.
DECIDE_WITHIN = "P1D"
REVIEW_LASTS = "P1D"
FIRST_REVIEW_AFTER = timedelta(hours=1)
# People ask for a package themselves, for as long as its policy allows. Nobody asks for them.
REQUESTOR_SETTINGS = {
    "enableTargetsToSelfAddAccess": True,
    "enableTargetsToSelfUpdateAccess": False,
    "enableTargetsToSelfRemoveAccess": True,
    "allowCustomAssignmentSchedule": False,
    "enableOnBehalfRequestorsToAddAccess": False,
    "enableOnBehalfRequestorsToUpdateAccess": False,
    "enableOnBehalfRequestorsToRemoveAccess": False,
    "onBehalfRequestors": [],
}
# A closed package's policy, from Phase 9: nobody can ask for it any more.
CLOSED_SETTINGS = {**REQUESTOR_SETTINGS, "enableTargetsToSelfAddAccess": False}
# A request in one of these states is still waiting, and can be cancelled.
PENDING = ("submitted", "pendingApproval", "scheduled")
# The order changes are made in: a package exists before its roles and policy, and both
# packages exist before either can exclude the other. A package closes before its requests are
# cancelled and its assignments end, and it is deleted last, after its policy.
ORDER = (
    "create",
    "update",
    "add-role",
    "remove-role",
    "create-policy",
    "update-policy",
    "cancel-request",
    "end-assignment",
    "add-incompatible",
    "remove-incompatible",
    "delete-policy",
    "delete",
)
# An account that a file does not name, or anything else the pipeline does not write.
OTHER = "?"


class PackageError(RuntimeError):
    """A reason to stop. The text is printed, so it must be safe to publish."""


def role_id(key: str, role: str) -> str:
    """The ID Terraform gives an application's role. The deploy stack's tests pin one."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://idac.invalid/{key}/roles/{role}"))


def get(token: str, path: str, what: str) -> dict:
    status, body = signin.call("GET", f"{GRAPH}/{path}", token)
    if status != 200:
        raise PackageError(f"could not read {what} (HTTP {status}), so the plan is incomplete")
    return json.loads(body)


def read_all(token: str, path: str, what: str) -> list[dict]:
    """Every page of a list. A list that could not be read is not an empty one, so stop."""
    url, found = f"{GRAPH}/{path}", []
    while url:
        status, body = signin.call("GET", url, token)
        if status != 200:
            raise PackageError(f"could not read {what} (HTTP {status}), so the plan is incomplete")
        page = json.loads(body)
        found += page["value"]
        url = page.get("@odata.nextLink")
    return found


def query(text: str) -> str:
    return urllib.parse.quote(text, safe="'/")


@dataclass(frozen=True)
class Resource:
    """An application in the catalog, as entitlement management knows it."""

    id: str
    origin: str  # The application's enterprise application
    roles: dict[str, str]  # The application's role ID -> the catalog's ID for that role
    scope: str | None  # The catalog's ID for the whole application


@dataclass(frozen=True)
class Package:
    """One of the pipeline's packages, as the catalog holds it."""

    id: str
    display_name: str
    description: str
    roles: dict[tuple[str, str], str]  # (application, role) -> the ID of that role in the package
    policies: tuple[dict, ...]
    incompatible: frozenset[str]  # The IDs of packages it excludes


def wanted(repo: Repository, environment: str) -> dict[str, dict]:
    """What each package that this tenant has should be, by account name rather than ID."""
    result = {}
    for key, package in sorted(repo.access_packages.items()):
        if environment not in package["environments"]:
            continue
        result[key] = {
            "displayName": package["displayName"],
            "description": f"{package['purpose']} (idac:{key})",
            "roles": sorted((r["application"], r["role"]) for r in package["roles"]),
            "policy": {
                "requestors": sorted(package["requestors"]),
                "approvers": sorted(package["approvers"]),
                "expiresAfter": package["expiresAfter"],
                "review": {
                    "every": package["review"]["every"],
                    "reviewers": sorted(package["review"]["reviewers"]),
                },
            },
            "incompatibleWith": sorted(package.get("incompatibleWith", [])),
            # Phase 9: it closes while an application it grants a role on is retiring.
            "closing": any(
                repo.applications.get(r["application"], {}).get("lifecycle") == "retiring"
                for r in package["roles"]
            ),
        }
    return result


def read_catalog(token: str, catalog: str, enterprise: dict[str, str]) -> dict[str, Resource]:
    """Each application in the catalog, by key. The catalog holds nothing else."""
    found, keys = {}, {sp: key for key, sp in enterprise.items()}
    path = f"{EM}/catalogs/{catalog}/resources?$expand=roles,scopes"
    for item in read_all(token, path, "the catalog's applications"):
        key = keys.get(item.get("originId"))
        if item.get("originSystem") != APPLICATION or key is None:
            raise PackageError(
                "the catalog holds something other than the pipeline's applications, "
                "and an administrator must remove it"
            )
        roles = {r["originId"]: r["id"] for r in item.get("roles", [])}
        scope = next((s["id"] for s in item.get("scopes", []) if s.get("isRootScope")), None)
        found[key] = Resource(item["id"], item["originId"], roles, scope)
    return found


def read_packages(
    token: str, catalog: str, repo: Repository, enterprise: dict[str, str]
) -> dict[str, Package]:
    """Every package in the catalog, by key. One the pipeline did not make stops the plan."""
    names = {
        role_id(key, role): (key, role)
        for key, app in repo.applications.items()
        for role in app.get("roles", [])
    }
    found: dict[str, Package] = {}
    where = query(f"catalog/id eq '{catalog}'")
    for item in read_all(token, f"{EM}/accessPackages?$filter={where}", "the catalog's packages"):
        if not (match := MARKER.search(item.get("description") or "")):
            raise PackageError(
                "the catalog holds a package the pipeline did not make, "
                "and an administrator must remove it"
            )
        key, ref = match.group(1), item["id"]
        if key in found:
            raise PackageError(f"{key}: more than one package in the catalog has this key")
        expand = "$expand=resourceRoleScopes($expand=role,scope)"
        detail = get(token, f"{EM}/accessPackages/{ref}?{expand}", f"the roles in {key}")
        roles = {}
        for granted in detail.get("resourceRoleScopes", []):
            role, scope = granted.get("role") or {}, granted.get("scope") or {}
            name = names.get(role.get("originId"))
            if (
                role.get("originSystem") != APPLICATION
                or name is None
                or enterprise.get(name[0]) != scope.get("originId")
            ):
                raise PackageError(f"{key}: holds a role the pipeline does not manage")
            roles[name] = granted["id"]
        where = query(f"accessPackage/id eq '{ref}'")
        listed = read_all(token, f"{EM}/assignmentPolicies?$filter={where}", f"{key}'s policies")
        policies = tuple(
            get(token, f"{EM}/assignmentPolicies/{p['id']}", f"{key}'s policy") for p in listed
        )
        path = f"{EM}/accessPackages/{ref}/incompatibleAccessPackages"
        excluded = read_all(token, path, f"the packages {key} excludes")
        found[key] = Package(
            ref,
            item.get("displayName") or "",
            item.get("description") or "",
            roles,
            policies,
            frozenset(e["id"] for e in excluded),
        )
    return found


def settings_of(policy: dict, names: dict[str, str]) -> dict:
    """A policy as a file would describe it, by account name. Anything the pipeline would not
    have written reads as "?", so that it differs from every file."""

    def accounts(subjects: list[dict] | None) -> list[str]:
        return sorted(
            names.get(s.get("userId"), OTHER) if s.get("@odata.type") == SINGLE_USER else OTHER
            for s in subjects or []
        )

    approval = policy.get("requestApprovalSettings") or {}
    stages = approval.get("stages") or []
    review = policy.get("reviewSettings") or {}
    pattern = ((review.get("schedule") or {}).get("recurrence") or {}).get("pattern") or {}
    expiration = policy.get("expiration") or {}
    every = {v: k for k, v in EVERY.items()}.get((pattern.get("type"), pattern.get("interval")))
    targets = policy.get("specificAllowedTargets")
    requestor = policy.get("requestorSettings") or {}
    return {
        "requestors": (
            accounts(targets)
            if policy.get("allowedTargetScope") == "specificDirectoryUsers"
            else [OTHER]
        ),
        "approvers": (
            accounts(stages[0].get("primaryApprovers"))
            if approval.get("isApprovalRequiredForAdd") and len(stages) == 1
            else [OTHER]
        ),
        "expiresAfter": (
            expiration.get("duration") if expiration.get("type") == "afterDuration" else OTHER
        ),
        "review": {
            "every": every if review.get("isEnabled") and every else OTHER,
            "reviewers": accounts(review.get("primaryReviewers")),
        },
        "requestorSettings": {k: requestor.get(k) for k in REQUESTOR_SETTINGS},
    }


def plan(
    wanted_now: dict[str, dict],
    found: dict[str, Package],
    names: dict[str, str],
    access: dict[str, tuple[list[dict], list[dict]]] | None = None,
) -> list[dict]:
    """The changes to make, in the order they must be made, so that two equal plans match.
    `access` holds, for each package that closes or goes, who holds it and who asked for it."""
    changes: list[dict] = []
    keys = {p.id: key for key, p in found.items()}
    access = access or {}
    for key in sorted(set(found) - set(wanted_now)):
        held, asked = access.get(key, ([], []))
        if held or asked:
            raise PackageError(
                f"{key}: no file gives this tenant the package, but {len(held)} hold it and "
                f"{len(asked)} request(s) are waiting. It is deleted only once it is empty, so "
                "it closes first, while its application is retiring"
            )
        for other in sorted(keys.get(i, OTHER) for i in found[key].incompatible):
            changes.append({"key": key, "action": "remove-incompatible", "other": other})
        for policy in found[key].policies:
            changes.append({"key": key, "action": "delete-policy", "policy": policy["id"]})
        changes.append({"key": key, "action": "delete"})
    for key, want in wanted_now.items():
        have = found.get(key)
        named = {"displayName": want["displayName"], "description": want["description"]}
        if have is None:
            changes.append({"key": key, "action": "create", **named})
        else:
            shown = {"displayName": have.display_name, "description": have.description}
            if fields := [f for f in named if shown[f] != named[f]]:
                changes.append({"key": key, "action": "update", "fields": fields, "to": named})
        present = set(have.roles) if have else set()
        for app, role in sorted(set(want["roles"]) - present):
            changes.append({"key": key, "action": "add-role", "application": app, "role": role})
        for app, role in sorted(present - set(want["roles"])):
            changes.append({"key": key, "action": "remove-role", "application": app, "role": role})
        closing = want.get("closing", False)
        settings = {**want["policy"], "closed": True} if closing else want["policy"]
        policy = {
            **want["policy"],
            "requestorSettings": CLOSED_SETTINGS if closing else REQUESTOR_SETTINGS,
        }
        if have is None or not have.policies:
            changes.append({"key": key, "action": "create-policy", "settings": settings})
        elif len(have.policies) > 1:
            raise PackageError(f"{key}: has more than one policy, and an administrator must decide")
        elif (current := settings_of(have.policies[0], names)) != policy:
            fields = sorted(f for f in policy if current[f] != policy[f])
            changes.append(
                {
                    "key": key,
                    "action": "update-policy",
                    "fields": fields,
                    "settings": settings,
                }
            )
        held, asked = access.get(key, ([], [])) if closing else ([], [])
        for request in asked:
            changes.append({"key": key, "action": "cancel-request", **request})
        for assignment in held:
            changes.append({"key": key, "action": "end-assignment", **assignment})
        excluded = {keys.get(i, OTHER) for i in have.incompatible} if have else set()
        if OTHER in excluded:
            raise PackageError(f"{key}: excludes a package the pipeline does not manage")
        for other in sorted(set(want["incompatibleWith"]) - excluded):
            changes.append({"key": key, "action": "add-incompatible", "other": other})
        for other in sorted(excluded - set(want["incompatibleWith"])):
            changes.append({"key": key, "action": "remove-incompatible", "other": other})
    return sorted(changes, key=lambda c: ORDER.index(c["action"]))


def describe(key: str, want: dict) -> str:
    """What verify reports for a package that matches its file."""
    policy, review = want["policy"], want["policy"]["review"]
    roles = ", ".join(f"{app} {role}" for app, role in want["roles"])
    line = (
        f"{key}: grants {roles}; asked for by {', '.join(policy['requestors'])}, approved by "
        f"{', '.join(policy['approvers'])}, lasts {policy['expiresAfter']}, reviewed every "
        f"{review['every']} by {', '.join(review['reviewers'])}"
    )
    if want["incompatibleWith"]:
        line += f"; nobody may also hold {', '.join(want['incompatibleWith'])}"
    if want.get("closing"):
        line += "; closed, with nobody holding it, because an application in it is retiring"
    return line


def summary(change: dict) -> str:
    action, key = change["action"], change["key"]
    if action in ("add-role", "remove-role"):
        return f"{action} {key}: {change['application']} {change['role']}"
    if action in ("add-incompatible", "remove-incompatible"):
        return f"{action} {key}: {change['other']}"
    if action in ("cancel-request", "end-assignment"):
        return f"{action} {key}: {change['who']}"
    if "fields" in change:
        return f"{action} {key}: {', '.join(change['fields'])}"
    return f"{action} {key}"


@dataclass(frozen=True)
class State:
    """Everything a plan, the deploy job, and verify need to know about packages."""

    catalog: str
    resources: dict[str, Resource]
    found: dict[str, Package]
    changes: list[dict]

    def bound(self) -> dict[str, str]:
        """The package each change goes to. One this release makes has none yet, written as ""."""
        keys = sorted(
            {c["key"] for c in self.changes} | {c["other"] for c in self.changes if "other" in c}
        )
        return {key: p.id if (p := self.found.get(key)) else "" for key in keys}

    @property
    def digest(self) -> str:
        """What an approval covers: the catalog, each change, and the packages it goes to."""
        return plan_rules.digest(
            {"catalog": self.catalog, "changes": self.changes, "packages": self.bound()}
        )


def read_state(
    token: str, repo: Repository, environment: str, catalog: str, enterprise: dict[str, str]
) -> State:
    """Read the catalog and plan this tenant's packages. Any failed read stops the run.

    `enterprise` gives each application's enterprise application, by key.
    """
    users = repo.environments[environment].get("users", {})
    names = {object_id: name for name, object_id in users.items()}
    wanted_now = wanted(repo, environment)
    resources = read_catalog(token, catalog, enterprise)
    found = read_packages(token, catalog, repo, enterprise)
    going = set(found) - set(wanted_now)
    closing = {key for key, want in wanted_now.items() if want["closing"] and key in found}
    access = {key: read_access(token, found[key].id, key, names) for key in sorted(going | closing)}
    for key, want in wanted_now.items():
        for app, role in want["roles"]:
            if app not in resources:
                raise PackageError(f"{key}: an administrator must add {app} to the catalog")
            if role_id(app, role) not in resources[app].roles:
                raise PackageError(
                    f"{key}: the catalog does not have {app}'s {role} role yet. A role must be "
                    "released before a package can grant it"
                )
    return State(catalog, resources, found, plan(wanted_now, found, names, access))


def read_access(
    token: str, package: str, key: str, names: dict[str, str]
) -> tuple[list[dict], list[dict]]:
    """Who holds a package now, and whose requests for it are still waiting, each by account
    name. Read only for a package that closes or goes, from Phase 9."""
    where = query(f"accessPackage/id eq '{package}'")
    path = f"{EM}/assignments?$filter={where}&$expand=target"
    held = [
        {"assignment": a["id"], "who": names.get((a.get("target") or {}).get("objectId"), OTHER)}
        for a in read_all(token, path, f"who holds {key}")
        if a.get("state") == "delivered"
    ]
    path = f"{EM}/assignmentRequests?$filter={where}&$expand=requestor"
    asked = [
        {"request": r["id"], "who": names.get((r.get("requestor") or {}).get("objectId"), OTHER)}
        for r in read_all(token, path, f"the requests for {key}")
        if r.get("state") in PENDING and r.get("requestType") != "adminRemove"
    ]
    return held, asked


def holders(token: str, state: State) -> set[tuple[str, str, str]]:
    """Who each package gives access to now, as (object ID, application key, role). The drift
    scan reads it, as idac-read, to tell access a package gave from access given by hand."""
    held = set()
    for key, package in sorted(state.found.items()):
        where = query(f"accessPackage/id eq '{package.id}'")
        path = f"{EM}/assignments?$filter={where}&$expand=target"
        for item in read_all(token, path, f"who holds {key}"):
            user = (item.get("target") or {}).get("objectId")
            if item.get("state") == "delivered" and user:
                held |= {(user, app, role) for app, role in package.roles}
    return held


# A write that got no answer, because the connection failed or timed out. It may have happened.
UNKNOWN = 0


def send(token: str, method: str, path: str, body: dict | None, wanted_status: int) -> tuple:
    """Entra's answer and its body: the wanted status, its negative for anything else, or
    UNKNOWN."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content_Type": "application/json"} if body is not None else {}
    try:
        status, answer = signin.call(method, f"{GRAPH}/{path}", token, data, **headers)
    except (OSError, http.client.HTTPException):
        return UNKNOWN, b""
    return (status if status == wanted_status else -status), answer


def policy_body(key: str, settings: dict, package: str, users: dict[str, str], start: str) -> dict:
    """The whole policy, as Graph takes it when one is made or replaced."""

    def single(accounts: list[str]) -> list[dict]:
        return [{"@odata.type": SINGLE_USER, "userId": users[a]} for a in accounts]

    pattern, interval = EVERY[settings["review"]["every"]]
    return {
        "displayName": f"idac:{key}",
        "description": "Who can ask for the package, who approves, when access ends, and how "
        "often it is reviewed",
        "allowedTargetScope": "specificDirectoryUsers",
        "specificAllowedTargets": single(settings["requestors"]),
        "expiration": {"type": "afterDuration", "duration": settings["expiresAfter"]},
        "requestorSettings": CLOSED_SETTINGS if settings.get("closed") else REQUESTOR_SETTINGS,
        "requestApprovalSettings": {
            "isApprovalRequiredForAdd": True,
            "isApprovalRequiredForUpdate": False,
            "stages": [
                {
                    "durationBeforeAutomaticDenial": DECIDE_WITHIN,
                    "isApproverJustificationRequired": False,
                    "isEscalationEnabled": False,
                    "durationBeforeEscalation": "PT0S",
                    "primaryApprovers": single(settings["approvers"]),
                    "fallbackPrimaryApprovers": [],
                    "escalationApprovers": [],
                    "fallbackEscalationApprovers": [],
                }
            ],
        },
        "reviewSettings": {
            "isEnabled": True,
            "expirationBehavior": "keepAccess",
            "isRecommendationEnabled": True,
            "isReviewerJustificationRequired": True,
            "isSelfReview": False,
            "schedule": {
                "startDateTime": start,
                "expiration": {"type": "afterDuration", "duration": REVIEW_LASTS},
                "recurrence": {
                    "pattern": {
                        "type": pattern,
                        "interval": interval,
                        "month": 0,
                        "dayOfMonth": 0,
                        "daysOfWeek": [],
                    },
                    "range": {"type": "noEnd", "numberOfOccurrences": 0},
                },
            },
            "primaryReviewers": single(settings["review"]["reviewers"]),
            "fallbackReviewers": [],
        },
        "questions": [],
        "accessPackage": {"id": package},
    }


def apply(
    token: str,
    state: State,
    users: dict[str, str],
    record: Callable[[dict], None],
    now: datetime,
) -> None:
    """Make every change in the plan, recording each request and what Entra answered.

    A refused request stops the run at once. Nothing is tried again, because a write that timed
    out may still have happened; the next plan shows what remains.
    """
    ids = {key: p.id for key, p in state.found.items()}
    start = (now + FIRST_REVIEW_AFTER).strftime("%Y-%m-%dT%H:%M:%SZ")

    def done(change: dict, method: str, path: str, body: dict | None, status: int) -> bytes:
        status, answer = send(token, method, path, body, status)
        record(
            {
                **change,
                "status": "unknown" if status == UNKNOWN else abs(status),
                "at": now.isoformat(),
            }
        )
        if status == UNKNOWN:
            raise PackageError(
                f"no answer came to {summary(change)}, so it may or may not have happened. "
                "The next plan shows what remains"
            )
        if status < 0:
            raise PackageError(f"Entra refused to {summary(change)} (HTTP {-status})")
        return answer

    for change in state.changes:
        action, key = change["action"], change["key"]
        found = state.found.get(key)
        if action == "create":
            body = {
                "displayName": change["displayName"],
                "description": change["description"],
                "isHidden": False,
                "catalog": {"id": state.catalog},
            }
            answer = done(change, "POST", f"{EM}/accessPackages", body, 201)
            ids[key] = json.loads(answer)["id"]
        elif action == "update":
            done(change, "PATCH", f"{EM}/accessPackages/{ids[key]}", change["to"], 204)
        elif action == "add-role":
            app, role = change["application"], change["role"]
            resource = state.resources[app]
            scope = {"originId": resource.origin, "originSystem": APPLICATION, "isRootScope": True}
            if resource.scope:
                scope["id"] = resource.scope
            body = {
                "role": {
                    "id": resource.roles[role_id(app, role)],
                    "originId": role_id(app, role),
                    "originSystem": APPLICATION,
                    "resource": {
                        "id": resource.id,
                        "originId": resource.origin,
                        "originSystem": APPLICATION,
                    },
                },
                "scope": scope,
            }
            done(change, "POST", f"{EM}/accessPackages/{ids[key]}/resourceRoleScopes", body, 201)
        elif action == "remove-role":
            granted = found.roles[(change["application"], change["role"])]
            path = f"{EM}/accessPackages/{ids[key]}/resourceRoleScopes/{granted}"
            done(change, "DELETE", path, None, 204)
        elif action == "create-policy":
            body = policy_body(key, change["settings"], ids[key], users, start)
            done(change, "POST", f"{EM}/assignmentPolicies", body, 201)
        elif action == "update-policy":
            current = found.policies[0]
            # A review already scheduled keeps its date, so that an edit does not move it.
            kept = ((current.get("reviewSettings") or {}).get("schedule") or {}).get(
                "startDateTime"
            )
            body = policy_body(key, change["settings"], ids[key], users, kept or start)
            body.update(id=current["id"], automaticRequestSettings=None)
            done(change, "PUT", f"{EM}/assignmentPolicies/{current['id']}", body, 200)
        elif action == "add-incompatible":
            path = f"{EM}/accessPackages/{ids[key]}/incompatibleAccessPackages/$ref"
            body = {"@odata.id": f"{GRAPH}/{EM}/accessPackages/{ids[change['other']]}"}
            done(change, "POST", path, body, 204)
        elif action == "remove-incompatible":
            other = ids[change["other"]]
            path = f"{EM}/accessPackages/{ids[key]}/incompatibleAccessPackages/{other}/$ref"
            done(change, "DELETE", path, None, 204)
        elif action == "cancel-request":
            path = f"{EM}/assignmentRequests/{change['request']}/cancel"
            done(change, "POST", path, None, 200)
        elif action == "end-assignment":
            body = {"requestType": "adminRemove", "assignment": {"id": change["assignment"]}}
            done(change, "POST", f"{EM}/assignmentRequests", body, 201)
        elif action == "delete-policy":
            done(change, "DELETE", f"{EM}/assignmentPolicies/{change['policy']}", None, 204)
        elif action == "delete":
            done(change, "DELETE", f"{EM}/accessPackages/{ids[key]}", None, 204)
