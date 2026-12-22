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
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from entra_iac import grants, packages, plan_rules, saml, synchronization
from entra_iac.pipeline import (
    Job,
    PipelineError,
    check_applications,
    policy_lines,
    report,
    write_output,
)
from entra_iac.repository import Repository

# The team that runs the pipeline. It owns what no application file gives an owner to: the
# Conditional Access policies and the access packages.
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
KEY = re.compile(r'\["([^"]+)"\]')


@dataclass(frozen=True)
class Finding:
    part: str
    subject: str  # The application, policy, or package key it is about.
    summary: str  # Safe to publish: keys, field names, and permissions, never values.
    severity: str
    owner: str  # A team, never a person.
    detail: object = field(default=None, compare=False)  # Private: evidence only.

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

    @property
    def result(self) -> str:
        if self.incomplete:
            return "incomplete"
        return "drift" if self.findings else "clean"


def owner_of(repo: Repository, key: str) -> str:
    return repo.applications.get(key, {}).get("technicalOwner", PIPELINE_OWNER)


def key_of(change: dict) -> str:
    """The key in a Terraform address: x in module.application["x"]."""
    found = KEY.search(change["address"])
    return found.group(1) if found else change["address"]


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


def deployed(job: Job) -> list[Finding]:
    return [
        Finding(
            "terraform",
            key_of(c),
            plan_rules.summary(c),
            terraform_severity(c),
            owner_of(job.repo, key_of(c)),
            c,
        )
        for c in job.make_plan()
    ]


def policies(job: Job) -> list[Finding]:
    found = replace(job, stack="policy").make_plan()
    return [
        Finding("policies", key_of(c), line, CRITICAL, PIPELINE_OWNER, c)
        for c, line in zip(found, policy_lines(found), strict=True)
    ]


def applications(job: Job) -> list[Finding]:
    problems, _, _ = check_applications(job)
    return [
        Finding("applications", key, f"{key}: {why}", reason_severity(why), owner_of(job.repo, key))
        for key, why in problems
    ]


def sign_on(job: Job) -> list[Finding]:
    return [
        Finding("sign-on", c["key"], saml.summary(c), HIGH, owner_of(job.repo, c["key"]), c)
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
        )
        for c in todo
    ]
    for problem in problems:  # Each is "<key>: <reason>".
        key = problem.split(":", 1)[0]
        found.append(Finding("provisioning", key, problem, HIGH, owner_of(job.repo, key)))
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
        )
        for c in job.grant_state().changes
    ]


def packaged(job: Job) -> list[Finding]:
    state = job.package_state()
    return [
        Finding("packages", c["key"], packages.summary(c), HIGH, PIPELINE_OWNER, c)
        for c in (state.changes if state else [])
    ]


# In this order. The parts after the first need what the deploy stack's plan read.
PARTS: dict[str, Callable[[Job], list[Finding]]] = {
    "terraform": deployed,
    "policies": policies,
    "applications": applications,
    "sign-on": sign_on,
    "provisioning": provisioning,
    "grants": granted,
    "packages": packaged,
}
NEEDS_TERRAFORM = {"applications", "sign-on", "provisioning", "packages"}


def scan(job: Job) -> Report:
    result = Report(job.environment, [], [], {})
    for name, part in PARTS.items():
        if name in NEEDS_TERRAFORM and "terraform" in result.incomplete:
            result.incomplete[name] = "not read, because the deploy stack could not be planned"
            continue
        try:
            result.findings += part(job)
        except (PipelineError, RuntimeError, OSError) as error:
            # These are written to be safe to print.
            result.incomplete[name] = str(error) or type(error).__name__
            continue
        result.scanned.append(name)
    return result


def lines(result: Report) -> list[str]:
    """Safe for a public log."""
    found = [
        f"{f.severity}: {f.summary} (owner {f.owner}; finding {f.id(result.environment)})"
        for f in sorted(result.findings, key=lambda f: (CRITICAL, HIGH, LOW).index(f.severity))
    ]
    found += [f"incomplete: {name}: {why}" for name, why in result.incomplete.items()]
    return found or ["no differences from the files"]


def run(root: Path, repo: Repository, environment: str, env=os.environ) -> int:
    try:
        job = Job(root, repo, environment, "read", env)
        result = scan(job)
        public = [f.public(environment) for f in result.findings]
        job.evidence.add(
            f"drift/{job.run}/{environment}.json",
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
            },
        )
    except (PipelineError, RuntimeError, OSError) as error:
        print(f"STOPPED  incomplete: {error}")
        return 1
    report(env, f"Drift in {environment}: {result.result}", lines(result))
    write_output(
        env,
        {
            "result": result.result,
            "scanned": json.dumps(result.scanned, separators=(",", ":")),
            "findings": json.dumps(public, sort_keys=True, separators=(",", ":")),
        },
    )
    return 1 if result.incomplete else 0
