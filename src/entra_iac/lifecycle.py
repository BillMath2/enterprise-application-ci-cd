"""Phase 9: retiring an application, in two ordinary releases that its file's lifecycle drives.

While it is `retiring`, Terraform turns off sign-in to its enterprise application, unless the
application provisions accounts in that tenant and so must keep running until they are
disabled. The consent job revokes its grants, and CI refuses any Conditional Access policy or
What If sign-in that still names it. This module keeps the quarantine clock, and reports what
still depends on the application before it goes.

The quarantine starts in each tenant when verify first passes with the application retiring.
Unrelated releases do not restart it, and returning to `active` ends it. It is kept as evidence:
each record's name says when, and which way, so nothing has to be read but the names.

Nothing here runs until Phase 9's tenant work starts, because until then CI refuses any lifecycle
but `active` (guardrails.RETIREMENT_STARTED).
"""

from __future__ import annotations

import re
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from entra_iac import grants, packages, repository
from entra_iac.synchronization import listed

if TYPE_CHECKING:  # pipeline imports this module.
    from entra_iac.pipeline import Evidence, Job

# The setting for how long an application stays retiring before it can be retired. About a day
# in this lab: Dev and Test can finish only after Prod's quarantine has passed, and all of it
# has to fit inside their 30-day trials.
QUARANTINE = timedelta(hours=24)
STAMP = "%Y%m%dT%H%M%SZ"
RECORD = re.compile(r"/([a-z][a-z0-9-]+)/(\d{8}T\d{6}Z)-(retiring|active)-")
SIGN_INS_FROM = timedelta(days=30)


def prefix(environment: str) -> str:
    return f"retirements/{environment}/"


def history(names: list[str]) -> dict[str, list[tuple[datetime, str]]]:
    """Each application's records, oldest first, as (when, retiring or active)."""
    found: dict[str, list[tuple[datetime, str]]] = {}
    for name in names:
        if match := RECORD.search(name):
            when = datetime.strptime(match.group(2), STAMP).replace(tzinfo=UTC)
            found.setdefault(match.group(1), []).append((when, match.group(3)))
    return {key: sorted(records) for key, records in found.items()}


def since(records: list[tuple[datetime, str]]) -> datetime | None:
    """When the current quarantine began: the first time verify passed with the application
    retiring after it was last active again. None if it is not retiring."""
    start = None
    for when, state in sorted(records):
        if state == "active":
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
        elif state == "active" and last == "retiring":
            evidence.add(f"{where}{key}/{stamp}-active-{job.run}.json", {"commit": job.commit})
            lines.append(f"{key}: active again, so its quarantine has ended")
        if state == "retiring" and (begun := since(records)):
            ends = begun + QUARANTINE
            lines.append(
                f"{key}: retiring since {begun:%Y-%m-%d %H:%M} UTC; it may be retired here from "
                f"{ends:%Y-%m-%d %H:%M} UTC"
            )
    return lines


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
