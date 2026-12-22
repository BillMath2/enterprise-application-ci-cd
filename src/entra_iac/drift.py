"""Phase 8: find where one tenant differs from the files. GitHub runs this as idac-read, and its
logs are public.

It never changes anything. A person either releases the files again, or changes them through a
pull request to accept what the tenant holds. Each difference is a finding, with a severity, an
owner, and evidence. A part of the scan that cannot be read makes it incomplete, never clean.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from entra_iac import (
    agents,
    grants,
    packages,
    plan_rules,
    repository,
    saml,
    signin,
    synchronization,
)
from entra_iac.pipeline import (
    GRAPH,
    Job,
    PipelineError,
    check_applications,
    policy_lines,
    report,
    write_output,
)
from entra_iac.repository import Repository

# The team that runs the pipeline. It owns what no application file gives an owner to: the
# Conditional Access policies, the access packages, the pipeline's own identities, and anything
# found outside the files.
PIPELINE_OWNER = "identity-team"
CRITICAL, HIGH, LOW = "critical", "high", "low"

# Fields of an application or enterprise application, by what changing one could let someone do.
# A change to any other field is high.
CRITICAL_FIELDS = {
    "api",
    "app_role_assignment_required",
    "fallback_public_client_enabled",
    "identifier_uris",
    "owners",
    "public_client",
    "sign_in_audience",
    "single_page_application",
    "web",  # Holds the redirect URIs.
}
LOW_FIELDS = {
    "description",
    "feature_tags",
    "marketing_url",
    "notification_email_addresses",
    "privacy_statement_url",
    "support_url",
    "tags",
    "terms_of_service_url",
}
# What verify's checks of an application can find, by how much it matters. Others are high.
CRITICAL_REASONS = (
    "accepts accounts from other tenants",
    "expected one",
    "has a secret or certificate",
    "has an owner other than the pipeline",
    "lets people in without being given access",
    "trusts an outside identity",
)
LOW_REASONS = ("is not listed under Enterprise applications",)
TRUST = "azuread_application_federated_identity_credential"


@dataclass(frozen=True)
class Finding:
    part: str
    subject: str  # The application, policy, or package key it is about.
    summary: str  # Safe to publish: keys, field names, and permissions, never values.
    severity: str
    owner: str  # A team, never a person.
    detail: object = field(default=None, compare=False)  # Private: evidence only.
    # The directory object it is about, so that the audit log can say who changed it last.
    target: str | None = field(default=None, compare=False)

    def id(self, environment: str) -> str:
        """The same difference has the same ID in every scan, so its issue can be found again."""
        text = json.dumps([environment, self.part, self.subject, self.summary])
        return hashlib.sha256(text.encode()).hexdigest()[:12]

    def public(self, environment: str) -> dict:
        return {
            "id": self.id(environment),
            "environment": environment,
            "part": self.part,
            "subject": self.subject,
            "summary": self.summary,
            "severity": self.severity,
            "owner": self.owner,
        }


@dataclass
class Report:
    environment: str
    findings: list[Finding]
    scanned: list[str]  # Every part that was read in full.
    incomplete: dict[str, str]  # Every part that was not, and why. Safe to publish.
    excepted: list[tuple[Finding, str]] = field(default_factory=list)  # With the date it ends.
    notes: list[str] = field(default_factory=list)

    @property
    def result(self) -> str:
        if self.incomplete:
            return "incomplete"
        return "drift" if self.findings else "clean"


def owner_of(repo: Repository, key: str) -> str:
    return repo.applications.get(key, {}).get("technicalOwner", PIPELINE_OWNER)


key_of = plan_rules.key_of


def terraform_severity(change: dict) -> str:
    what = plan_rules.action(change)
    if what in ("delete", "replace") or change["type"] == TRUST:
        return CRITICAL
    if what != "update":
        return HIGH  # Something the files make is missing from the tenant.
    fields = set(plan_rules.changed_fields(change))
    if fields & CRITICAL_FIELDS:
        return CRITICAL
    return LOW if fields and fields <= LOW_FIELDS else HIGH


def reason_severity(reason: str) -> str:
    if any(r in reason for r in CRITICAL_REASONS):
        return CRITICAL
    return LOW if any(r in reason for r in LOW_REASONS) else HIGH


# Each part of the scan. A part reads only, and returns what differs from the files.


ENTERPRISE = "service_principal_object_id"


def made(job: Job, key: str, which: str = ENTERPRISE) -> str | None:
    """An application's object ID, or its enterprise application's, as the deploy stack made it."""
    return (job.outputs().get(key) or {}).get(which)


def deployed(job: Job) -> list[Finding]:
    return [
        Finding(
            "terraform",
            key_of(c),
            plan_rules.summary(c),
            terraform_severity(c),
            owner_of(job.repo, key_of(c)),
            c,
            target=(c["before"] or {}).get("object_id"),
        )
        for c in job.make_plan()
    ]


def policies(job: Job) -> list[Finding]:
    found = replace(job, stack="policy").make_plan()
    return [
        Finding(
            "policies", key_of(c), line, CRITICAL, PIPELINE_OWNER, c, (c["before"] or {}).get("id")
        )
        for c, line in zip(found, policy_lines(found), strict=True)
    ]


def applications(job: Job) -> list[Finding]:
    problems, _, _ = check_applications(job)
    return [
        Finding(
            "applications",
            key,
            f"{key}: {why}",
            reason_severity(why),
            owner_of(job.repo, key),
            target=made(job, key, ENTERPRISE if "enterprise" in why else "object_id"),
        )
        for key, why in problems
    ]


def sign_on(job: Job) -> list[Finding]:
    return [
        Finding(
            "sign-on",
            c["key"],
            saml.summary(c),
            HIGH,
            owner_of(job.repo, c["key"]),
            c,
            made(job, c["key"]),
        )
        for c in job.sign_on_changes()
    ]


def provisioning(job: Job) -> list[Finding]:
    todo, problems, _ = job.provisioning()
    found = [
        Finding(
            "provisioning",
            c["key"],
            synchronization.summary(c),
            HIGH,
            owner_of(job.repo, c["key"]),
            c,
            made(job, c["key"]),
        )
        for c in todo
    ]
    for problem in problems:  # Each is "<key>: <reason>".
        key = problem.split(":", 1)[0]
        found.append(
            Finding(
                "provisioning", key, problem, HIGH, owner_of(job.repo, key), target=made(job, key)
            )
        )
    return found


def granted(job: Job) -> list[Finding]:
    # A grant no file asks for is one too many. One a file asks for that is missing takes
    # nothing away from anyone.
    return [
        Finding(
            "grants",
            c["key"],
            grants.summary(c),
            CRITICAL if c["action"] == "revoke" else LOW,
            owner_of(job.repo, c["key"]),
            c,
            made(job, c["key"]),
        )
        for c in job.grant_state().changes
    ]


def packaged(job: Job) -> list[Finding]:
    state = job.package_state()
    return [
        Finding("packages", c["key"], packages.summary(c), HIGH, PIPELINE_OWNER, c)
        for c in (state.changes if state else [])
    ]


def agented(job: Job) -> list[Finding]:
    """Phase 10: each AI agent's objects, and its role on the test tool. An identity that is on
    when its file says it should be off, because it expired or is retiring, is critical, and so
    is a role the pipeline did not give it."""
    state = job.agent_state()
    if state is None:
        return []
    granted = job.agent_grants(job.grant_state())
    return [
        Finding(
            "agents",
            c["key"],
            agents.summary(c),
            CRITICAL if c["action"] in ("disable", "revoke") else HIGH,
            job.repo.agents[c["key"]]["technicalOwner"],
            c,
        )
        for c in state.changes + (granted.changes if granted else [])
    ]


# What the pipeline does not manage. Terraform cannot report it: it sees only what it made.

GITHUB = "https://token.actions.githubusercontent.com"
PERMISSIONS = repository.IDENTITY_PERMISSIONS
DEFAULT_ACCESS = "00000000-0000-0000-0000-000000000000"  # An assignment that grants no role.


listed = synchronization.listed  # A refusal stops the part, because it is not an empty list.


def known(job: Job, kind: str) -> dict[str, dict]:
    """The objects outside the pipeline that this tenant is expected to hold, by ID: its protected
    objects, and those policies/drift.json lists."""
    items = [
        *job.repo.policies["protected-objects"]["environments"][job.environment],
        *job.repo.policies["drift"]["known"][job.environment],
    ]
    return {item["id"]: item for item in items if item["type"] == kind}


def own_subject(job: Job) -> str:
    """How GitHub names this job when it signs in: repo:<owner>@<ID>/<name>@<ID>:environment:<x>."""
    return signin.subject(signin.github_token(job.env))


def github_environment(identity: str, environment: str) -> str:
    """The GitHub environment each pipeline identity trusts, as the bootstrap makes it."""
    return environment if identity == "deploy" else f"{environment}-{identity}"


def short_name(job: Job, object_id: str | None) -> str:
    """An account's name in the environment file, such as test1, or else its object ID."""
    names = {item: name for name, item in job.manifest.get("users", {}).items()}
    return names.get(object_id, object_id or "?")


def outside_applications(job: Job) -> list[Finding]:
    managed = {plan_rules.KEY_PREFIX + key for key in job.repo.applications}
    own = set(job.manifest["clientIds"].values())
    # Phase 10: an agent's blueprint is an application, which the agents part checks.
    if state := job.agent_state():
        own |= {f.blueprint["appId"] for f in state.found.values() if f.blueprint}
    expected = known(job, "application")
    return [
        Finding(
            "outside-applications",
            app["id"],
            f"an application no file manages: {app['id']}, client {app['appId']}",
            HIGH,
            PIPELINE_OWNER,
            app,
            app["id"],
        )
        for app in job.applications()
        if app.get("notes") not in managed and app["appId"] not in own and app["id"] not in expected
    ]


def outside_policies(job: Job) -> list[Finding]:
    """Conditional Access policies the policy stack did not make. A known one, such as a
    Microsoft-managed policy, must keep the state policies/drift.json records for it."""
    managed = set(replace(job, stack="policy").outputs().values())
    expected = known(job, "conditionalAccessPolicy")
    found, seen = [], set()
    for policy in listed(job.graph(), "identity/conditionalAccess/policies?$select=id,state"):
        ref, item = policy["id"], expected.get(policy["id"])
        seen.add(ref)
        if ref in managed:
            continue
        if item is None:
            line = f"a Conditional Access policy no file manages: {ref}, {policy['state']}"
        elif item["state"] != policy["state"]:
            line = f"known policy {ref} is {policy['state']}, not {item['state']}"
        else:
            continue
        found.append(Finding("outside-policies", ref, line, HIGH, PIPELINE_OWNER, policy, ref))
    for ref in sorted(set(expected) - seen):
        line = f"known policy {ref} no longer exists"
        found.append(Finding("outside-policies", ref, line, LOW, PIPELINE_OWNER, target=ref))
    return found


def pipeline_identities(job: Job) -> list[Finding]:
    """Each of the pipeline's own identities has no secret, certificate, or owner, and trusts
    only its own GitHub environment. The bootstrap state, which would show this, is the
    administrator's alone."""
    ask, found = job.graph(), []
    prefix = own_subject(job).rsplit(":environment:", 1)[0]
    fields = "id,passwordCredentials,keyCredentials"
    for name, client in sorted(job.manifest["clientIds"].items()):
        label = f"idac-{name}"

        def finding(
            line: str, severity: str, detail: object, target: str, label: str = label
        ) -> None:
            found.append(
                Finding(
                    "pipeline-identities",
                    label,
                    f"{label}: {line}",
                    severity,
                    PIPELINE_OWNER,
                    detail,
                    target,
                )
            )

        app = ask("GET", f"applications(appId='{client}')?$select={fields}")
        enterprise = ask("GET", f"servicePrincipals(appId='{client}')?$select={fields}")
        for what, item, kind in (
            ("application", app, "applications"),
            ("enterprise application", enterprise, "servicePrincipals"),
        ):
            if item.get("passwordCredentials") or item.get("keyCredentials"):
                finding(f"its {what} has a secret or certificate", CRITICAL, item, item["id"])
            if owners := listed(ask, f"{kind}/{item['id']}/owners?$select=id"):
                finding(f"its {what} has an owner", CRITICAL, owners, item["id"])
        wanted = {
            "issuer": GITHUB,
            "subject": f"{prefix}:environment:{github_environment(name, job.environment)}",
            "audiences": [signin.AUDIENCE],
        }
        path = f"applications/{app['id']}/federatedIdentityCredentials"
        trusts = [{key: t.get(key) for key in wanted} for t in listed(ask, path)]
        if any(t != wanted for t in trusts):
            line = "trusts something other than its own GitHub environment"
            finding(line, CRITICAL, trusts, app["id"])
        if wanted not in trusts:
            finding("does not trust its own GitHub environment", HIGH, trusts, app["id"])
    return found


def graph_grants(job: Job) -> list[Finding]:
    """Every Graph permission granted in the tenant, to anything. The grants part checks the
    pipeline's applications against their files; this finds every other grant, such as one made
    by hand to an application no file manages, or to one of the pipeline's own identities."""
    ask = job.graph()
    graph = grants.read_graph(job.token(GRAPH))
    managed = {
        made["service_principal_object_id"]
        for made in job.outputs().values()
        if made.get("service_principal_object_id")
    }
    expected = known(job, "servicePrincipal")
    given = repository.identity_permissions(job.root)
    identities: dict[str, tuple[str, set[str]]] = {}
    for name, client in sorted(job.manifest["clientIds"].items()):
        wanted = set(given["identities"].get(name, []))
        if "catalogId" in job.manifest:
            wanted |= set(given["withCatalog"].get(name, []))
        if "agent" in job.manifest["clientIds"]:
            wanted |= set(given["withAgent"].get(name, []))
        enterprise = ask("GET", f"servicePrincipals(appId='{client}')?$select=id")
        identities[enterprise["id"]] = (f"idac-{name}", wanted)
    names = {role: name for name, role in graph.roles.items()}
    held: dict[str, set[str]] = {holder: set() for holder in identities}
    path = f"servicePrincipals/{graph.id}/appRoleAssignedTo?$select=principalId,appRoleId"
    for item in listed(ask, path):
        role = names.get(item["appRoleId"], item["appRoleId"])
        held.setdefault(item["principalId"], set()).add(role)
    found = []

    def finding(holder: str, line: str, severity: str) -> None:
        label = identities[holder][0] if holder in identities else holder
        found.append(
            Finding(
                "graph-grants", label, f"{label}: {line}", severity, PIPELINE_OWNER, None, holder
            )
        )

    for holder, roles in sorted(held.items()):
        if holder in managed or holder in expected:
            continue
        if holder in identities:
            wanted = identities[holder][1]
            for role in sorted(roles - wanted):
                finding(
                    holder,
                    f"holds {role} (application), which {PERMISSIONS} does not give it",
                    CRITICAL,
                )
            for role in sorted(wanted - roles):
                finding(
                    holder,
                    f"does not hold {role} (application), which {PERMISSIONS} gives it",
                    HIGH,
                )
        else:
            for role in sorted(roles):
                finding(holder, f"holds {role} (application), which no file gives it", CRITICAL)
    where = urllib.parse.quote(f"resourceId eq '{graph.id}'", safe="'")
    path = f"oauth2PermissionGrants?$filter={where}&$select=clientId,consentType,principalId,scope"
    for grant in listed(ask, path):
        holder = grant["clientId"]
        if holder in managed or holder in expected:
            continue
        everyone = grant["consentType"] == "AllPrincipals"
        who = "everyone" if everyone else short_name(job, grant.get("principalId"))
        for scope in sorted((grant.get("scope") or "").split()):
            finding(
                holder, f"holds {scope} (delegated) for {who}, which no file gives it", CRITICAL
            )
    return found


def access(job: Job) -> list[Finding]:
    """Everyone given a role on one of the pipeline's applications, other than by an access
    package. In a tenant that no package file lists, that is everyone given one."""
    ask = job.graph()
    state = job.package_state()
    held = packages.holders(job.token(GRAPH), state) if state else set()
    roles = {
        packages.role_id(key, role): role
        for key, app in job.repo.applications.items()
        for role in app.get("roles", [])
    }
    roles[DEFAULT_ACCESS] = "default access"
    # Phase 10: a role for applications, held by the pipeline's own agent identity, is the test
    # tool's role, which the agents part checks.
    for_applications = {
        packages.role_id(key, role)
        for key, app in job.repo.applications.items()
        for role in app.get("applicationRoles", [])
    }
    agented = job.agent_state() if for_applications else None
    identities = {
        agent.identity["id"]
        for agent in (agented.found.values() if agented else [])
        if agent.identity
    }
    found = []
    for key, made in sorted(job.outputs().items()):
        if not (enterprise := made.get("service_principal_object_id")):
            continue
        fields = "principalId,principalType,appRoleId"
        path = f"servicePrincipals/{enterprise}/appRoleAssignedTo?$select={fields}"
        for item in listed(ask, path):
            role = roles.get(item["appRoleId"], item["appRoleId"])
            if (item["principalId"], key, role) in held:
                continue
            if item["appRoleId"] in for_applications and item["principalId"] in identities:
                continue
            who = f"{item['principalType'].lower()} {short_name(job, item['principalId'])}"
            line = f"{key}: {who} holds {role} without an access package"
            owner = owner_of(job.repo, key)
            found.append(Finding("access", key, line, HIGH, owner, item, enterprise))
    return found


# In this order. A part is not read when a part it needs could not be.
PARTS: dict[str, Callable[[Job], list[Finding]]] = {
    "terraform": deployed,
    "policies": policies,
    "applications": applications,
    "sign-on": sign_on,
    "provisioning": provisioning,
    "grants": granted,
    "packages": packaged,
    "agents": agented,
    "outside-applications": outside_applications,
    "outside-policies": outside_policies,
    "pipeline-identities": pipeline_identities,
    "graph-grants": graph_grants,
    "access": access,
}
NEEDS = {
    "applications": ("terraform",),
    "sign-on": ("terraform",),
    "provisioning": ("terraform",),
    "packages": ("terraform",),
    "outside-policies": ("policies",),
    "graph-grants": ("terraform",),
    "access": ("terraform", "packages"),
}


def except_accepted(job: Job, result: Report) -> None:
    """Set aside each finding policies/drift.json accepts until a date that has not passed."""
    accepted = {
        e["finding"]: e
        for e in job.repo.policies["drift"]["exceptions"]
        if e["environment"] == job.environment
    }
    kept = []
    for found in result.findings:
        ref = found.id(job.environment)
        if (entry := accepted.pop(ref, None)) is None:
            kept.append(found)
        elif date.fromisoformat(entry["expires"]) >= job.now.date():
            result.excepted.append((found, entry["expires"]))
        else:
            kept.append(found)
            result.notes.append(f"the exception for finding {ref} expired on {entry['expires']}")
    if not result.incomplete:
        result.notes += [f"the exception for finding {ref} matches nothing" for ref in accepted]
    result.findings = kept


def scan(job: Job) -> Report:
    result = Report(job.environment, [], [], {})
    for name, part in PARTS.items():
        if missing := [n for n in NEEDS.get(name, ()) if n in result.incomplete]:
            result.incomplete[name] = f"not read, because the {missing[0]} part could not be"
            continue
        try:
            result.findings += part(job)
        except (PipelineError, RuntimeError, OSError) as error:
            # These are written to be safe to print.
            result.incomplete[name] = str(error) or type(error).__name__
            continue
        result.scanned.append(name)
    except_accepted(job, result)
    return result


# Who made each change, from the directory audit log.

AUDIT_PERMISSION = "AuditLog.Read.All"
AUDIT_DAYS = 30  # The longest a tenant keeps its audit log, with P1 or P2. Free keeps 7.


def reads_audit_log(job: Job) -> bool:
    """Only once bootstrap/terraform/permissions.json gives idac-read the permission to."""
    return repository.reads_audit_log(job.root)


def who_changed(job: Job, targets: set[str]) -> dict[str, str]:
    """The last change the audit log records to each target: who made it, what, and when. It
    reads every entry of the last AUDIT_DAYS, filtered only by date, which Graph documents,
    and finds each target in them. A refusal leaves who unknown, and the scan still counts."""
    if not targets:
        return {}
    if not reads_audit_log(job):
        return dict.fromkeys(targets, f"not known: idac-read does not hold {AUDIT_PERMISSION} yet")
    since = (job.now - timedelta(days=AUDIT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    where = urllib.parse.quote(f"activityDateTime ge {since}")
    try:
        entries = listed(job.graph(), f"auditLogs/directoryAudits?$filter={where}")
    except (PipelineError, RuntimeError, OSError) as error:
        return dict.fromkeys(targets, f"not known: {error}")
    latest: dict[str, dict] = {}
    for entry in entries:
        for resource in entry.get("targetResources") or []:
            ref = resource.get("id")
            if ref in targets and entry["activityDateTime"] > latest.get(ref, {}).get(
                "activityDateTime", ""
            ):
                latest[ref] = entry
    clients = {client: f"idac-{name}" for name, client in job.manifest["clientIds"].items()}

    def who(entry: dict) -> str:
        by = entry.get("initiatedBy") or {}
        if user := (by.get("user") or {}).get("id"):
            return short_name(job, user)
        app = (by.get("app") or {}).get("appId")
        return clients.get(app, f"application {app or '?'}")

    return {
        ref: (
            f"{who(latest[ref])}: {latest[ref].get('activityDisplayName') or 'a change'}, "
            f"on {latest[ref]['activityDateTime'][:10]}"
            if ref in latest
            else f"not found in the last {AUDIT_DAYS} days of the audit log"
        )
        for ref in targets
    }


# A scheduled scan that finds the one before it too long ago reports the gap.

STAMP = "%Y%m%dT%H%M%SZ"
MAX_GAP = timedelta(hours=26)  # A daily schedule, with time to spare.


def missed_since(job: Job, prefix: str) -> str:
    """On a scheduled run only: when the scan before this one ran, if that was too long ago."""
    if job.env.get("GITHUB_EVENT_NAME") != "schedule":
        return ""
    stamps = sorted(name[len(prefix) :][:16] for name in job.evidence.names(prefix))
    if not stamps:
        return ""
    last = datetime.strptime(stamps[-1], STAMP).replace(tzinfo=UTC)
    return last.isoformat() if job.now - last > MAX_GAP else ""


def lines(result: Report) -> list[str]:
    """Safe for a public log."""
    found = [
        f"{f.severity}: {f.summary} (owner {f.owner}; finding {f.id(result.environment)})"
        for f in sorted(result.findings, key=lambda f: (CRITICAL, HIGH, LOW).index(f.severity))
    ]
    found += [
        f"excepted until {until}: {f.summary} (finding {f.id(result.environment)})"
        for f, until in result.excepted
    ]
    found += [f"incomplete: {name}: {why}" for name, why in result.incomplete.items()]
    found += [f"note: {note}" for note in result.notes]
    return found or ["no differences from the files"]


def run(root: Path, repo: Repository, environment: str, env=os.environ) -> int:
    """Scan, save the report, and pass the findings on. This succeeds whenever the report was
    saved, even for an incomplete scan: the issue job, which reports that, fails for it."""
    try:
        job = Job(root, repo, environment, "read", env)
        result = scan(job)
        prefix = f"drift/{environment}/"
        missed = missed_since(job, prefix)
        evidence = f"{prefix}{job.now.strftime(STAMP)}-{job.run}.json"
        changed = who_changed(job, {f.target for f in result.findings if f.target})
        public = [
            {
                **f.public(environment),
                "changedBy": changed.get(f.target or "", "not known: it names no object"),
            }
            for f in result.findings
        ]
        excepted = [{**f.public(environment), "until": until} for f, until in result.excepted]
        job.evidence.add(
            evidence,
            {
                "environment": environment,
                "commit": job.commit,
                "scannedAt": job.now.isoformat(),
                "result": result.result,
                "scanned": result.scanned,
                "incomplete": result.incomplete,
                "findings": [
                    {**p, "detail": f.detail} for p, f in zip(public, result.findings, strict=True)
                ],
                "excepted": excepted,
                "notes": result.notes,
                "missedSince": missed,
            },
        )
    except (PipelineError, RuntimeError, OSError) as error:
        print(f"STOPPED  incomplete: {error}")
        return 1
    if missed:
        result.notes.append(f"the scan before this one ran at {missed}")
    report(env, f"Drift in {environment}: {result.result}", lines(result))

    def packed(value: object) -> str:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))

    write_output(
        env,
        {
            "result": result.result,
            "scanned": packed(result.scanned),
            "incomplete": packed(result.incomplete),
            "findings": packed(public),
            "excepted": packed(excepted),
            "evidence": evidence,
            "missed": missed,
        },
    )
    return 0
