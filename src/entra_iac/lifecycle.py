"""Phase 9: retiring an application, in two ordinary releases that its file's lifecycle drives.

While it is `retiring`, Terraform turns off sign-in to its enterprise application, unless the
application provisions accounts in that tenant and so must keep running until they are
disabled. The consent job revokes its grants, and CI refuses any Conditional Access policy or
What If sign-in that still names it. This module keeps the quarantine clock, and reports what
still depends on the application before it goes.

The quarantine starts in each tenant when verify first passes with the application retiring.
Unrelated releases do not restart it, and returning to `active` ends it. It is kept as evidence:
each record's name says when, and which way, so nothing has to be read but the names.

Once it is `retired`, the plan lets Terraform delete it only after checking, in that tenant, that
the quarantine has passed and that nothing still depends on it. Entra keeps a deleted application
for 30 days. The deploy job records its original IDs, and only those can come back: an
administrator restores them, the file lists them under `restore`, and Terraform imports them.

Nothing here runs until Phase 9's tenant work starts, because until then CI refuses any lifecycle
but `active` (guardrails.RETIREMENT_STARTED).
"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from entra_iac import grants, packages, plan_rules, repository, signin
from entra_iac.synchronization import listed

GRAPH = "https://graph.microsoft.com"

if TYPE_CHECKING:  # pipeline imports this module.
    from entra_iac.pipeline import Evidence, Job

# The setting for how long an application stays retiring before it can be retired. About a day
# in this lab: Dev and Test can finish only after Prod's quarantine has passed, and all of it
# has to fit inside their 30-day trials.
QUARANTINE = timedelta(hours=24)
STAMP = "%Y%m%dT%H%M%SZ"
RECORD = re.compile(r"/([a-z][a-z0-9-]+)/(\d{8}T\d{6}Z)-(retiring|active|retired)-")
# A retired record's name also holds the original application's and enterprise application's IDs.
UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ORIGINALS = re.compile(rf"-retired-.*-app-({UUID})-sp-({UUID})\.json$")
SIGN_INS_FROM = timedelta(days=30)


def prefix(environment: str) -> str:
    return f"retirements/{environment}/"


def history(names: list[str]) -> dict[str, list[tuple[datetime, str]]]:
    """Each application's records, oldest first, as (when, retiring, active, or retired)."""
    found: dict[str, list[tuple[datetime, str]]] = {}
    for name in names:
        if match := RECORD.search(name):
            when = datetime.strptime(match.group(2), STAMP).replace(tzinfo=UTC)
            found.setdefault(match.group(1), []).append((when, match.group(3)))
    return {key: sorted(records) for key, records in found.items()}


def since(records: list[tuple[datetime, str]]) -> datetime | None:
    """When the current quarantine began: the first time verify passed with the application
    retiring after it was last active again, or last retired. None if it is not retiring."""
    start = None
    for when, state in sorted(records):
        if state in ("active", "retired"):
            start = None
        elif start is None:
            start = when
    return start


def record(job: Job, evidence: Evidence) -> list[str]:
    """After verify passes: start the clock of each application now retiring, and end it for each
    one that is active again. Return a line for each."""
    where = prefix(job.environment)
    found = history(evidence.names(where))
    stamp = job.now.strftime(STAMP)
    lines = []
    for key, app in sorted(job.repo.applications.items()):
        records = found.get(key, [])
        last = records[-1][1] if records else None
        state = app["lifecycle"]
        if state == "retiring" and last != "retiring":
            evidence.add(f"{where}{key}/{stamp}-retiring-{job.run}.json", {"commit": job.commit})
            records.append((job.now, "retiring"))
        elif state == "active" and last in ("retiring", "retired"):
            evidence.add(f"{where}{key}/{stamp}-active-{job.run}.json", {"commit": job.commit})
            lines.append(f"{key}: active again, so its quarantine has ended")
        if state == "retiring" and (begun := since(records)):
            ends = begun + QUARANTINE
            lines.append(
                f"{key}: retiring since {begun:%Y-%m-%d %H:%M} UTC; it may be retired here from "
                f"{ends:%Y-%m-%d %H:%M} UTC"
            )
    return lines


def records(job: Job) -> dict[str, list[tuple[datetime, str]]]:
    return history(job.evidence.names(prefix(job.environment)))


def deletable(job: Job, found: dict[str, list[tuple[datetime, str]]]) -> frozenset[str]:
    """The retired applications whose quarantine has passed here, which a plan may delete. The
    plan job checks the rest before anyone approves it (retirement_problems)."""
    return frozenset(
        key
        for key, app in job.repo.applications.items()
        if app["lifecycle"] == "retired"
        and (begun := since(found.get(key, []))) is not None
        and job.now >= begun + QUARANTINE
    )


def was_retired(found: dict[str, list[tuple[datetime, str]]]) -> frozenset[str]:
    """The applications this tenant last saw retired. One of them can come back only by being
    imported, never by being made again."""
    return frozenset(key for key, records in found.items() if records[-1][1] == "retired")


def originals(job: Job, key: str) -> tuple[str, str] | None:
    """The IDs recorded when the application was last retired here."""
    names = sorted(job.evidence.names(f"{prefix(job.environment)}{key}/"))
    found = [m.groups() for n in names if (m := ORIGINALS.search(n))]
    return found[-1] if found else None


def deleted(changes: list[dict]) -> dict[str, dict[str, str]]:
    """The applications a plan deletes, with their objects' IDs and client ID, by key."""
    found: dict[str, dict[str, str]] = {}
    for change in changes:
        if (
            plan_rules.action(change) != "delete"
            or change["type"] not in plan_rules.APPLICATION_TYPES
        ):
            continue
        key, before = plan_rules.key_of(change), change["before"] or {}
        which = (
            "servicePrincipal" if change["type"] == "azuread_service_principal" else "application"
        )
        found.setdefault(key, {})[which] = before.get("object_id")
        if which == "application":
            found[key]["client"] = before.get("client_id")
    return found


def retirement_problems(job: Job, changes: list[dict], found: dict) -> list[str]:
    """Every reason not to delete what the plan deletes, checked as idac-read before anyone
    approves: only retired applications, one retirement at a time, the quarantine passed, the
    pipeline the only owner, and nothing left that depends on it. Its access packages, whose
    files go with it, are deleted only once nobody holds them and no request is waiting: the
    package code checks that in the same plan."""
    from entra_iac import guardrails  # guardrails is loaded first; this avoids a loop.

    going = deleted(changes)
    if not going:
        return []
    problems = []
    retired = {k for k in going if job.repo.applications.get(k, {}).get("lifecycle") == "retired"}
    groups = [g for g in guardrails.retirement_groups(job.repo, "retired") if set(g) & retired]
    if len(groups) > 1:
        problems.append(
            "one retirement in each release, not " + "; ".join(", ".join(g) for g in groups)
        )
    token, ask = job.token(GRAPH), job.graph()
    graph = grants.read_graph(token)
    deploy = [job.manifest["deployObjectId"]]
    policies = listed(ask, "identity/conditionalAccess/policies?$select=id,conditions")
    for key in sorted(retired):
        ids = going[key]
        begun = since(found.get(key, []))
        if begun is None:
            problems.append(f"{key}: was never retiring here, so it cannot be retired yet")
        elif job.now < begun + QUARANTINE:
            problems.append(
                f"{key}: its quarantine here ends at {begun + QUARANTINE:%Y-%m-%d %H:%M} UTC"
            )
        enterprise, application = ids.get("servicePrincipal"), ids.get("application")
        for kind, item in (("applications", application), ("servicePrincipals", enterprise)):
            if (
                item
                and [o["id"] for o in listed(ask, f"{kind}/{item}/owners?$select=id")] != deploy
            ):
                problems.append(f"{key}: idac-deploy must be the only owner of what is deleted")
        if enterprise:
            held = grants.read_found(
                token, grants.Target(enterprise, ids.get("client", ""), application or ""), graph
            )
            if held.present() or held.others:
                problems.append(f"{key}: still holds grants")
            given = listed(ask, f"servicePrincipals/{enterprise}/appRoleAssignedTo?$select=id")
            if given:
                problems.append(f"{key}: {len(given)} still have access to it")
        client = ids.get("client")
        if client and any(client in named(p) for p in policies):
            problems.append(f"{key}: a Conditional Access policy still names it")
        problems += accounts_problems(job, key)
    return problems


def named(policy: dict) -> list[str]:
    """The applications a Conditional Access policy includes or excludes."""
    apps = (policy.get("conditions") or {}).get("applications") or {}
    return [*(apps.get("includeApplications") or []), *(apps.get("excludeApplications") or [])]


def accounts_problems(job: Job, key: str) -> list[str]:
    """The accounts it provisions in this tenant must all be disabled before it goes. The sample
    app reports how many are active, with no names, at its provisioning address."""
    endpoint = job.repo.applications[key]["environments"][job.environment].get("provisioning")
    if not endpoint:
        return []
    try:
        status, body = signin.call("GET", endpoint)
        active = (json.loads(body).get("accounts") or {}).get("active") if status == 200 else None
    except (OSError, ValueError):
        active = None
    if active is None:
        return [f"{key}: could not confirm that the accounts it provisions are disabled"]
    return [f"{key}: {active} account(s) it provisions are still active"] if active else []


def restore_problems(job: Job, changes: list[dict], found: dict) -> list[str]:
    """An application comes back from retired only as the original objects, imported. Making it
    again would give it new IDs, so a plan that would is refused."""
    problems = []
    gone = was_retired(found)
    for key, app in sorted(job.repo.applications.items()):
        restore = app["environments"][job.environment].get("restore")
        if restore is None:
            continue
        # The same check before and after it comes back, since the file keeps listing them.
        if originals(job, key) != (restore["application"], restore["servicePrincipal"]):
            problems.append(
                f"{key}: restore must list the objects recorded when it was last retired here"
            )
    for change in changes:
        key = plan_rules.key_of(change)
        if (
            key in gone
            and plan_rules.action(change) == "create"
            and change["type"] in plan_rules.APPLICATION_TYPES
        ):
            problems.append(
                f"{change['address']}: was retired here, so it comes back only by restoring its "
                "original objects and listing them under restore"
            )
    return problems


def record_retired(job: Job, changes: list[dict]) -> None:
    """After deploy deleted them: each retired application's original IDs, for its restore."""
    stamp, where = job.now.strftime(STAMP), prefix(job.environment)
    for key, ids in sorted(deleted(changes).items()):
        objects = f"app-{ids.get('application')}-sp-{ids.get('servicePrincipal')}"
        name = f"{where}{key}/{stamp}-retired-{job.run}-{objects}.json"
        job.evidence.add(name, {"commit": job.commit, **ids})


def retiring(job: Job) -> list[str]:
    return sorted(k for k, app in job.repo.applications.items() if app["lifecycle"] == "retiring")


def dependencies(job: Job, state: grants.State) -> tuple[dict, list[str]]:
    """What still depends on each application being retired in this tenant: its grants, who has
    been given access and how many of them are guests, the access packages that name it, its
    certificates, and whether anyone signed in to it lately. No recorded activity is not enough
    reason to delete it: this is for the person who approves the release to read."""
    keys = retiring(job)
    if not keys:
        return {}, []
    outputs, ask = job.outputs(), job.graph()
    named = packages.wanted(job.repo, job.environment)
    clients = {key: made.get("client_id") for key, made in outputs.items()}
    report, lines = {}, []
    for key in keys:
        enterprise = (outputs.get(key) or {}).get("service_principal_object_id")
        if not enterprise:
            lines.append(f"{key}: this tenant has no enterprise application for it")
            continue
        held = sorted(f"{p} ({k})" for k, p in state.found.get(key, grants.NOTHING).present())
        path = f"servicePrincipals/{enterprise}/appRoleAssignedTo?$select=principalId,principalType"
        assigned = listed(ask, path)
        guests = 0
        for item in assigned:
            if item.get("principalType") == "User":
                user = ask("GET", f"users/{item['principalId']}?$select=userType")
                guests += user.get("userType") == "Guest"
        names = sorted(p for p, want in named.items() if any(a == key for a, _ in want["roles"]))
        found = ask("GET", f"servicePrincipals/{enterprise}?$select=keyCredentials")
        ends = sorted(c.get("endDateTime", "")[:10] for c in found.get("keyCredentials") or [])
        signed_in = recent_sign_ins(job, ask, clients.get(key))
        report[key] = {
            "grants": held,
            "assignments": len(assigned),
            "guests": guests,
            "packages": names,
            "certificatesEnding": ends,
            "signInsInTheLast30Days": signed_in,
        }
        lines.append(
            f"{key}: {len(held)} Graph grant(s); {len(assigned)} assignment(s), {guests} to "
            f"guests; packages: {', '.join(names) or 'none'}; {len(ends)} certificate(s)"
            f"{', the last ending ' + ends[-1] if ends else ''}; sign-ins in the last 30 days: "
            f"{signed_in}"
        )
    return report, lines


def recent_sign_ins(job: Job, ask, client: str | None) -> str:
    """Whether anyone signed in to the application in the last 30 days. The sign-in log needs
    AuditLog.Read.All, from Phase 8, and P1 or P2, so this says when it could not look."""
    if not client:
        return "not known: it has no client ID here"
    if not repository.reads_audit_log(job.root):
        return "not known: idac-read does not hold AuditLog.Read.All yet"
    start = (job.now - SIGN_INS_FROM).strftime("%Y-%m-%dT%H:%M:%SZ")
    where = urllib.parse.quote(f"appId eq '{client}' and createdDateTime ge {start}", safe="'")
    try:
        found = ask("GET", f"auditLogs/signIns?$filter={where}&$top=1").get("value", [])
    except RuntimeError as error:
        return f"not known: {error}"
    return "yes" if found else "none recorded"
