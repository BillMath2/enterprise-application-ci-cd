"""Plan, deploy, and verify one environment. GitHub runs this; logs are public.

Detailed output goes to private evidence. Only sanitized lines are printed.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cached_property
from pathlib import Path

from entra_iac import (
    agents,
    grants,
    guardrails,
    lifecycle,
    packages,
    plan_rules,
    saml,
    signin,
    synchronization,
    what_if,
)
from entra_iac.bootstrap import RULES_FROM, Shell, moment
from entra_iac.repository import Repository

PLAN_LIFETIME = timedelta(hours=24)
COMMIT = re.compile(r"^[0-9a-f]{40}$")
GRAPH = "https://graph.microsoft.com"
STORAGE = "https://storage.azure.com"
# A new application can take a moment to appear everywhere in Entra, so verify looks again.
LOOKS, LOOK_EVERY = 6, 10  # About a minute in all.
sleep = time.sleep  # Replaced in tests.


class PipelineError(Exception):
    """A reason to stop. The text is printed, so it must be safe to publish."""


class Evidence:
    """The write-once container. Every name is new, so nothing is ever replaced."""

    def __init__(self, account: str, token: str) -> None:
        self.base = f"https://{account}.blob.core.windows.net/evidence"
        self.token = token

    def add(self, name: str, content: dict | str) -> None:
        text = content if isinstance(content, str) else json.dumps(content, indent=2)
        status, _ = signin.call(
            "PUT",
            f"{self.base}/{urllib.parse.quote(name)}",
            self.token,
            text.encode(),
            x_ms_version="2021-12-02",
            x_ms_blob_type="BlockBlob",
        )
        if status != 201:
            raise PipelineError(f"could not save evidence (HTTP {status})")

    def names(self, prefix: str) -> list[str]:
        found, marker = [], ""
        while True:
            query = {"restype": "container", "comp": "list", "prefix": prefix, "marker": marker}
            url = f"{self.base}?{urllib.parse.urlencode(query)}"
            status, body = signin.call("GET", url, self.token, x_ms_version="2021-12-02")
            if status != 200:
                raise PipelineError(f"could not read evidence (HTTP {status})")
            text = body.decode("utf-8-sig")
            found += re.findall(r"<Name>([^<]+)</Name>", text)
            match = re.search(r"<NextMarker>([^<]+)</NextMarker>", text)
            if not match:
                return found
            marker = match.group(1)


@dataclass
class Job:
    root: Path
    repo: Repository
    environment: str
    identity: str
    env: Mapping[str, str]
    shell: Shell = field(default_factory=Shell)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    stack: str = "deploy"  # Or "policy", from Phase 6.

    def __post_init__(self) -> None:
        self.manifest = self.repo.environments[self.environment]
        if problem := signin.settings_problem(self.manifest, self.env, self.identity):
            raise PipelineError(problem)
        if "deployObjectId" not in self.manifest:
            raise PipelineError(f"{self.environment} has not been set up yet")
        self.commit = self.env["GITHUB_SHA"]
        self.run = f"{self.env['GITHUB_RUN_ID']}-{self.env['GITHUB_RUN_ATTEMPT']}"
        self.folder = self.root / "terraform" / "stacks" / self.stack

    def token(self, resource: str) -> str:
        return signin.exchange(signin.github_token(self.env), self.env, resource)

    @property
    def evidence(self) -> Evidence:
        # A new token each time, because a long step can outlive an old one.
        return Evidence(self.env["STATE_STORAGE_ACCOUNT"], self.token(STORAGE))

    def owners(self, target: grants.Target) -> tuple[list[str], list[str]]:
        """Who owns an application, and who owns its enterprise application."""
        token = self.token(GRAPH)
        found = [
            graph_get(token, f"{kind}/{item}/owners?$select=id")["value"]
            for kind, item in (
                ("applications", target.application_id),
                ("servicePrincipals", target.enterprise_id),
            )
        ]
        return [o["id"] for o in found[0]], [o["id"] for o in found[1]]

    def grant_state(self) -> grants.State:
        """Every Graph grant of every managed application, read as this job's identity."""
        return grants.read_state(self.token(GRAPH), self.repo, self.applications())

    def applications(self) -> list[dict]:
        token, found = self.token(GRAPH), []
        url = f"{GRAPH}/v1.0/applications?$select=id,appId,displayName,notes&$top=100"
        while url:
            status, body = signin.call("GET", url, token)
            if status != 200:
                raise PipelineError(f"could not list applications (HTTP {status})")
            page = json.loads(body)
            found += page["value"]
            url = page.get("@odata.nextLink")
        return found

    def outputs(self) -> dict:
        """What Terraform last recorded: each application in the deploy stack, and each policy's
        object ID in the policy stack. Run after make_plan."""
        name = "applications" if self.stack == "deploy" else "policies"
        found = self.terraform("output", "-no-color", "-json", name, missing_ok=True)
        return json.loads(found) if found else {}

    def sign_on_changes(self) -> list[dict]:
        """SAML applications whose active certificate is not the one their file marks."""
        wanted = saml.wanted(self.repo)
        if not wanted:
            return []
        outputs, token, current = self.outputs(), self.token(GRAPH), {}
        for key in wanted:
            item = (outputs.get(key) or {}).get("service_principal_object_id")
            path = f"servicePrincipals/{item}?$select=preferredTokenSigningKeyThumbprint"
            found = graph_get(token, path, missing_ok=True) if item else None
            current[key] = (found or {}).get("preferredTokenSigningKeyThumbprint")
        return saml.pending(wanted, outputs, current)

    def activate(self, activations: list[dict]) -> None:
        """Make each SAML application sign with the certificate its file marks active."""
        outputs, token = self.outputs(), self.token(GRAPH)
        for change in activations:
            made = outputs.get(change["key"]) or {}
            thumbprint = (made.get("signing_certificates") or {}).get(change["activate"])
            if thumbprint is None:
                raise PipelineError(f"{saml.summary(change)}: Terraform did not make it")
            body = json.dumps({"preferredTokenSigningKeyThumbprint": thumbprint}).encode()
            item = made["service_principal_object_id"]
            status, _ = signin.call(
                "PATCH",
                f"{GRAPH}/v1.0/servicePrincipals/{item}",
                token,
                body,
                Content_Type="application/json",
            )
            if status != 204:
                raise PipelineError(f"Entra refused to {saml.summary(change)} (HTTP {status})")

    def graph(self) -> synchronization.Ask:
        """Requests to Microsoft Graph as this job's identity. A refusal stops the job. It signs
        in at the first request, so a tenant with nothing to read never signs in."""
        token = ""

        def ask(method: str, path: str, body: dict | None = None) -> dict:
            nonlocal token
            token = token or self.token(GRAPH)
            data = None if body is None else json.dumps(body).encode()
            headers = {} if data is None else {"Content_Type": "application/json"}
            status, answer = signin.call(method, f"{GRAPH}/v1.0/{path}", token, data, **headers)
            if status >= 400:
                raise synchronization.GraphError(status, answer)
            return json.loads(answer or b"{}")

        return ask

    def provisioning(self) -> tuple[list[dict], list[str], dict[str, synchronization.Found]]:
        """What to change in provisioning, why it cannot be changed, and what was read."""
        wanted = synchronization.wanted(self.repo, self.environment)
        if not wanted:
            return [], [], {}
        outputs, ask = self.outputs(), self.graph()
        todo, problems, found = [], [], {}
        for key, settings in wanted.items():
            enterprise = (outputs.get(key) or {}).get("service_principal_object_id")
            found[key] = synchronization.read(ask, enterprise, settings["on"])
            more, wrong = synchronization.changes(key, settings, found[key], self.environment)
            todo += more
            problems += [f"{key}: {reason}" for reason in wrong]
        return todo, problems, found

    def provision(self, todo: list[dict], found: dict[str, synchronization.Found]) -> None:
        """Make the planned provisioning changes, one application at a time."""
        ask = self.graph()
        wanted = synchronization.wanted(self.repo, self.environment)
        for key in sorted({c["key"] for c in todo}):
            mine = [c for c in todo if c["key"] == key]
            synchronization.apply(ask, found[key], mine, wanted[key]["users"])

    def package_state(self) -> packages.State | None:
        """This tenant's access packages, read as this job's identity, or None when no package
        file lists the tenant and it records no catalog. Such a tenant never reads one, so none
        of its identities needs a permission for it. One that records a catalog reads it even
        with no package file left, so that a package whose file has gone is deleted. Run after
        make_plan."""
        catalog = self.manifest.get("catalogId")
        if not packages.wanted(self.repo, self.environment) and catalog is None:
            return None
        if catalog is None:
            raise PipelineError(
                f"{self.environment} has access packages, but its environment file records no "
                "catalogId"
            )
        enterprise = {
            key: made["service_principal_object_id"]
            for key, made in self.outputs().items()
            if made.get("service_principal_object_id")
        }
        if guardrails.RETIREMENT_STARTED:
            # Phase 9: a retired application has left Terraform's outputs, but the catalog, and
            # any of its packages still to be deleted, name its original enterprise application.
            for key, app in self.repo.applications.items():
                if app["lifecycle"] == "retired" and key not in enterprise:
                    if ids := lifecycle.originals(self, key):
                        enterprise[key] = ids[1]
        return packages.read_state(
            self.token(GRAPH), self.repo, self.environment, catalog, enterprise
        )

    def agent_state(self) -> agents.State | None:
        """This tenant's AI agents, from Phase 10, read as this job's identity, or None when no
        agent file lists the tenant. Such a tenant never reads Agent ID, so none of its
        identities needs a permission for it."""
        if not agents.has_agent(self.repo, self.environment):
            return None
        # How GitHub names this repository, from this job's own token: the blueprint trusts the
        # same repository's environment for the agent's runs.
        prefix = signin.subject(signin.github_token(self.env)).rsplit(":environment:", 1)[0]
        try:
            return agents.read_state(
                self.graph(),
                self.repo,
                self.environment,
                prefix,
                self.manifest["clientIds"]["agent"],
                self.now.date(),
            )
        except synchronization.GraphError as error:
            raise PipelineError(f"could not read the agents: {error}") from None

    def agent_grants(self, state: grants.State) -> agents.Grants | None:
        """Phase 10: the test tool's role for each agent identity, read as this job's identity,
        or None when no agent file lists the tenant. state gives the tool's enterprise
        application, which is one of the applications the pipeline makes."""
        if not agents.has_agent(self.repo, self.environment):
            return None
        tool = state.targets.get(self.repo.policies["agent-tools"]["application"])
        try:
            return agents.grant_state(
                self.graph(),
                self.repo,
                self.environment,
                self.manifest["clientIds"]["agent"],
                tool.enterprise_id if tool else None,
                self.now.date(),
            )
        except synchronization.GraphError as error:
            raise PipelineError(f"could not read the agents' roles: {error}") from None

    def make_packages(self, state: packages.State, record) -> None:
        users = self.manifest.get("users", {})
        packages.apply(self.token(GRAPH), state, users, record, self.now)

    def terraform(self, *args: str, missing_ok: bool = False) -> str:
        env = {
            "ARM_USE_OIDC": "true",
            "ARM_CLIENT_ID": self.env["AZURE_CLIENT_ID"],
            "ARM_TENANT_ID": self.env["AZURE_TENANT_ID"],
            "TF_IN_AUTOMATION": "true",
            "TF_INPUT": "false",
            "TF_LOG": "",
            "TF_VAR_environment": self.environment,
            "TF_VAR_tenant_id": self.manifest["tenantId"],
            **self.variables,
        }
        result = self.shell.run("terraform", *args, env=env, cwd=self.folder)
        if result.code != 0 and missing_ok:
            return ""
        if result.code != 0:
            name = f"errors/{self.run}/{self.identity}-{args[0]}.txt"
            self.evidence.add(name, f"{result.err}\n{result.out}")
            if "prevent_duplicate_names" in result.err:
                raise PipelineError(
                    "an application with this key or name already exists. "
                    "See docs/runbooks/interrupted-release.md"
                )
            raise PipelineError(f"terraform {args[0]} failed. Details are in evidence: {name}")
        return result.out

    @cached_property
    def variables(self) -> dict[str, str]:
        """What this job's stack needs, beyond the environment and the tenant."""
        if self.stack == "deploy":
            return {
                "TF_VAR_deploy_object_id": self.manifest["deployObjectId"],
                "TF_VAR_manifests": str((self.root / "applications").resolve()),
            }
        # A policy names applications by key, and their client IDs come from deployment state.
        # Policies are planned before deploy runs, so a policy can name only an application
        # that an earlier release made.
        deployed = replace(self, stack="deploy")
        deployed.init()
        clients = {key: app["client_id"] for key, app in deployed.outputs().items()}
        for key, manifest in sorted(self.repo.conditional_access.items()):
            named = set(manifest["applications"]) - {"all"}
            if self.environment in manifest["environments"] and (missing := named - set(clients)):
                raise PipelineError(
                    f"{key}: names {', '.join(sorted(missing))}, which an earlier release must "
                    "make first"
                )
        return {
            "TF_VAR_groups": json.dumps(self.manifest.get("groups", {})),
            "TF_VAR_applications": json.dumps(clients),
        }

    def init(self) -> None:
        account = self.env["STATE_STORAGE_ACCOUNT"]
        self.terraform("init", "-no-color", f"-backend-config=storage_account_name={account}")

    def make_plan(self) -> list[dict]:
        self.init()
        # idac-read may not write to state, and a lock is a write.
        lock = ["-lock=false"] if self.identity == "read" else ["-lock-timeout=60s"]
        self.terraform("plan", "-no-color", "-out=current.tfplan", *lock)
        return plan_rules.changes(json.loads(self.terraform("show", "-json", "current.tfplan")))

    def refuse_unsafe(self, found: list[dict]) -> None:
        # Phase 9: what this tenant has recorded about retirements. Nothing is read before
        # Phase 9's tenant work starts, since until then no application can be anything but active.
        history = lifecycle.records(self) if guardrails.RETIREMENT_STARTED else {}
        problems = plan_rules.check(
            found,
            self.environment,
            "deploy",
            self.repo.policies,
            self.applications() if found else [],
            self.manifest["deployObjectId"],
            self.now.date(),
            lifecycle.deletable(self, history),
        )
        if self.identity == "read":
            # Only idac-read can see objects the pipeline does not own yet, so the plan job,
            # which signs in as idac-read, checks them before anyone approves.
            problems += self.adoption_problems(found)
            if guardrails.RETIREMENT_STARTED:
                problems += lifecycle.retirement_problems(self, found, history)
                problems += lifecycle.restore_problems(self, found, history)
        if problems:
            raise PipelineError("refused: " + "; ".join(problems))

    def adoption_problems(self, found: list[dict]) -> list[str]:
        """An application to adopt must already meet the rules, and so must its enterprise app.

        An administrator prepares it first: see docs/runbooks/import-an-application.md.
        """
        # A restored application, from Phase 9, is checked by lifecycle.restore_problems instead:
        # it is the pipeline's own original, and may trust the identity its file names.
        restored = {
            key
            for key, app in self.repo.applications.items()
            if "restore" in app["environments"][self.environment]
        }
        adopting = [
            c
            for c in found
            if plan_rules.action(c) == "adopt" and plan_rules.key_of(c) not in restored
        ]
        if not adopting:
            return []
        token, problems = self.token(GRAPH), []
        for change in adopting:
            where, before = change["address"], change["before"] or {}
            app = f"applications/{before.get('object_id')}"
            found_app = graph_get(
                token, f"{app}?$select=createdDateTime,passwordCredentials,keyCredentials"
            )
            # The tenant's rule against secrets covers only applications made after RULES_FROM.
            made = moment(found_app.get("createdDateTime"))
            if made is None or made <= moment(RULES_FROM):
                problems.append(
                    f"{where}: the application to adopt is older than the tenant's rule "
                    "against secrets, so nothing would stop a secret being added to it"
                )
            if found_app["passwordCredentials"] or found_app["keyCredentials"]:
                problems.append(f"{where}: the application to adopt has a secret or certificate")
            if graph_get(token, f"{app}/federatedIdentityCredentials")["value"]:
                problems.append(f"{where}: the application to adopt trusts an outside identity")
            sp = f"servicePrincipals(appId='{before.get('client_id')}')"
            enterprise = graph_get(
                token, f"{sp}?$select=id,passwordCredentials,keyCredentials", missing_ok=True
            )
            if enterprise is None:
                continue  # It has no enterprise application yet.
            owners = graph_get(token, f"servicePrincipals/{enterprise['id']}/owners?$select=id")
            if [o["id"] for o in owners["value"]] != [self.manifest["deployObjectId"]]:
                problems.append(
                    f"{where}: idac-deploy must be the only owner of its enterprise application"
                )
            if enterprise["passwordCredentials"] or enterprise["keyCredentials"]:
                problems.append(f"{where}: its enterprise application has a secret or certificate")
        return problems

    def refuse_stale(self, evidence: Evidence) -> None:
        """Every commit that ever started changing this tenant must lead to this one.

        Every write job counts, so an older release can undo no application, grant, or policy.
        """
        started = [
            name
            for prefix in ("deployments/", "consents/", "policies/", "agents/")
            for name in evidence.names(prefix)
        ]
        for commit in sorted({n.split("/")[1] for n in started}):
            if not COMMIT.match(commit):
                raise PipelineError("a deployment record has an unexpected name")
            check = self.shell.run(
                "git", "merge-base", "--is-ancestor", commit, self.commit, cwd=self.root
            )
            if check.code != 0:
                raise PipelineError(f"a newer or unrelated release already started: {commit[:7]}")


def graph_get(token: str, path: str, missing_ok: bool = False) -> dict | None:
    """Read one thing from Microsoft Graph. With missing_ok, None means it does not exist."""
    status, body = signin.call("GET", f"{GRAPH}/v1.0/{path}", token)
    if status == 404 and missing_ok:
        return None
    if status != 200:
        raise PipelineError(f"could not read from Microsoft Graph (HTTP {status})")
    return json.loads(body)


def write_output(env: Mapping[str, str], values: dict[str, str]) -> None:
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        file.writelines(f"{key}={value}\n" for key, value in values.items())


def report(env: Mapping[str, str], title: str, lines: list[str]) -> None:
    for line in lines:
        print(f"  {line}")
    if path := env.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as file:
            file.write(f"### {title}\n\n" + "".join(f"- `{line}`\n" for line in lines) + "\n")


def described(repo: Repository, item: dict) -> dict:
    """A grant change as the record keeps it: the API, the permission, its type and tier, and,
    for a grant, the reason and review date its file gives."""
    tiers, _ = guardrails.allowlist_tiers(repo.policies["permission-allowlist"])
    asked = next(
        (
            p
            for p in repo.applications[item["key"]].get("graphPermissions", [])
            if (p["value"], p["type"]) == (item["permission"], item["type"])
        ),
        {},
    )
    return {
        "api": "Microsoft Graph",
        **item,
        "tier": tiers.get((item["permission"].lower(), item["type"]), "not listed"),
        "justification": asked.get("justification"),
        "reviewBy": asked.get("reviewBy"),
    }


def grant_line(repo: Repository, item: dict) -> str:
    """Safe for a public log. The tier tells an approver how closely to look."""
    line = grants.summary(item)
    return f"{line}, {described(repo, item)['tier']}" if item["action"] == "grant" else line


def deploy_digest(
    found: list[dict],
    activations: list[dict],
    provisioning: list[dict],
    packaged: packages.State | None = None,
) -> str:
    """What a Prod approval of deploy covers: Terraform's changes, certificates to activate,
    provisioning to set up, and access packages to change, with the packages they go to. Without
    the last three, it is the digest of Terraform's changes alone."""
    package_changes = packaged.changes if packaged else []
    if not activations and not provisioning and not package_changes:
        return plan_rules.digest(found)
    parts = [{"terraform": found}, {"activations": activations}]
    if provisioning:
        parts.append({"provisioning": provisioning})
    if packaged and package_changes:
        parts.append({"packages": packaged.digest})
    return plan_rules.digest(parts)


def consent_digest(
    state: grants.State,
    granted: agents.Grants | None,
    bound: dict[str, str] | None = None,
    planned: dict | None = None,
) -> str:
    """What an approval of the consent job covers: the Graph grants and the objects they go to,
    and, from Phase 10, the agents' roles and theirs. Without the agents' roles, it is the digest
    of the grants alone."""
    graph = grants.digest(state.changes, state.bound() if bound is None else bound)
    if not granted or not granted.changes:
        return graph
    return plan_rules.digest({"grants": graph, "agents": granted.digest(planned)})


def refuse_provisioning(problems: list[str]) -> None:
    if problems:
        raise PipelineError("refused: " + "; ".join(problems))


def deploy_lines(
    found: list[dict],
    activations: list[dict],
    provisioning: list[dict],
    package_changes: list[dict] = (),
) -> list:
    return (
        [plan_rules.summary(c) for c in found]
        + [saml.summary(a) for a in activations]
        + [synchronization.summary(p) for p in provisioning]
        + [packages.summary(c) for c in package_changes]
    )


def refuse_unsafe_policies(job: Job, found: list[dict]) -> None:
    """Checked when the policies are planned, and again just before they change."""
    emergency = job.manifest.get("groups", {}).get(guardrails.EMERGENCY)
    problems = plan_rules.check_policies(
        found, job.environment, job.repo.policies, emergency, job.now.date()
    )
    if problems:
        raise PipelineError("refused: " + "; ".join(problems))


def policy_lines(found: list[dict]) -> list[str]:
    """Each change, with the policy's state before and after it, since turning one on is the
    change that can lock people out."""
    lines = []
    for change in found:
        before = (change["before"] or {}).get("state")
        after = (change["after"] or {}).get("state")
        line = plan_rules.summary(change)
        lines.append(
            line if before == after else f"{line}: {before or 'none'} to {after or 'none'}"
        )
    return lines


def plan(job: Job) -> None:
    found = job.make_plan()
    job.refuse_unsafe(found)
    activations = job.sign_on_changes()
    provisioning, problems, _ = job.provisioning()
    refuse_provisioning(problems)
    packaged = job.package_state()
    package_changes = packaged.changes if packaged else []
    # Read after Terraform's plan, so that a grant can be planned for an application this
    # release makes: it is named by its key, and its grants are all new.
    state = job.grant_state()
    # Phase 10: the test tool's role, for an agent identity that may be made in this release.
    granted = job.agent_grants(state)
    consent_targets = {**state.bound(), **(granted.bound() if granted else {})}
    consent_changes = bool(state.changes or (granted and granted.changes))
    # Phase 9: what still depends on an application this release starts to retire.
    retiring, retiring_lines = lifecycle.dependencies(job, state)
    policy = replace(job, stack="policy")
    policies = policy.make_plan()
    refuse_unsafe_policies(policy, policies)
    # Phase 10: only a tenant that an agent file lists has any.
    agented = job.agent_state()
    result = {
        "commit": job.commit,
        "environment": job.environment,
        "plannedAt": job.now.isoformat(),
        "digest": deploy_digest(found, activations, provisioning, packaged),
        "changes": found,
        "activations": activations,
        "provisioning": provisioning,
        "packages": package_changes,
        # The package each change goes to. One this release makes has none yet.
        "packageTargets": packaged.bound() if packaged else {},
    }
    job.evidence.add(f"plans/{job.run}/deploy.json", result)
    job.evidence.add(
        f"plans/{job.run}/consent.json",
        {
            **result,
            "digest": consent_digest(state, granted),
            "targets": consent_targets,
            "changes": [described(job.repo, c) for c in state.changes],
            "agentChanges": granted.changes if granted else [],
        },
    )
    job.evidence.add(
        f"plans/{job.run}/policy.json",
        {
            **{k: result[k] for k in ("commit", "environment", "plannedAt")},
            "digest": plan_rules.digest(policies),
            "changes": policies,
        },
    )
    lines = deploy_lines(found, activations, provisioning, package_changes) or ["no changes"]
    report(job.env, f"Plan for {job.environment}", lines)
    grant_lines = [grant_line(job.repo, c) for c in state.changes]
    grant_lines += [agents.summary(c) for c in (granted.changes if granted else [])]
    grant_lines = grant_lines or ["no changes"]
    report(job.env, f"Grants planned for {job.environment}", grant_lines)
    report(
        job.env, f"Policies planned for {job.environment}", policy_lines(policies) or ["no changes"]
    )
    if retiring:
        job.evidence.add(f"plans/{job.run}/dependencies.json", retiring)
        report(job.env, f"What depends on what is retiring in {job.environment}", retiring_lines)
    if agented:
        job.evidence.add(
            f"plans/{job.run}/agent.json",
            {
                **{k: result[k] for k in ("commit", "environment", "plannedAt")},
                "digest": agented.digest,
                "changes": agented.changes,
                "objects": agented.bound(),
            },
        )
        lines = [agents.summary(c) for c in agented.changes] or ["no changes"]
        report(job.env, f"Agents planned for {job.environment}", lines)
    write_output(
        job.env,
        {
            "deploy_changes": (
                "true" if found or activations or provisioning or package_changes else "false"
            ),
            "deploy_digest": result["digest"],
            "consent_changes": "true" if consent_changes else "false",
            "consent_digest": consent_digest(state, granted),
            # The objects each grant goes to. The consent job holds the approval to these.
            "consent_targets": json.dumps(consent_targets, sort_keys=True, separators=(",", ":")),
            "policy_changes": "true" if policies else "false",
            "policy_digest": plan_rules.digest(policies),
            "agent_changes": "true" if agented and agented.changes else "false",
            "agent_digest": agented.digest if agented else "",
            "planned_at": result["plannedAt"],
        },
    )


def refuse_old_plan(job: Job) -> None:
    planned_at = datetime.fromisoformat(job.env["PLANNED_AT"])
    if not timedelta(0) <= job.now - planned_at <= PLAN_LIFETIME:
        raise PipelineError("the plan is more than 24 hours old. Run the plan again")


def unconfirmed_activations(job: Job) -> list[dict]:
    """Certificates still to be made active, looking again for a while as Entra catches up.

    Entra can answer with the old active certificate for a moment after the change."""
    for look in range(1, LOOKS + 1):
        left = job.sign_on_changes()
        if not left or look == LOOKS:
            return left
        sleep(LOOK_EVERY)
    return left


def unconfirmed_provisioning(job: Job) -> list[dict]:
    """Provisioning changes still to make, looking again for a while as Entra catches up."""
    for look in range(1, LOOKS + 1):
        left, problems, _ = job.provisioning()
        refuse_provisioning(problems)
        if not left or look == LOOKS:
            return left
        sleep(LOOK_EVERY)
    return left


def unconfirmed_packages(job: Job) -> list[dict]:
    """Package changes still to make, looking again for a while as Entra catches up."""
    for look in range(1, LOOKS + 1):
        left = job.package_state()
        if left is None or not left.changes or look == LOOKS:
            return left.changes if left else []
        sleep(LOOK_EVERY)
    return []


def deploy(job: Job) -> None:
    refuse_old_plan(job)
    job.refuse_stale(job.evidence)
    found = job.make_plan()
    activations = job.sign_on_changes()
    # Read again as this job's identity: the saved settings are checked at the moment of change.
    provisioning, problems, read = job.provisioning()
    packaged = job.package_state()
    package_changes = packaged.changes if packaged else []
    if deploy_digest(found, activations, provisioning, packaged) != job.env["DEPLOY_DIGEST"]:
        raise PipelineError("the tenant or the plan changed after it was made. Run the plan again")
    job.refuse_unsafe(found)
    refuse_provisioning(problems)
    record = f"deployments/{job.commit}/{job.run}"
    changes = len(found) + len(activations) + len(provisioning) + len(package_changes)
    job.evidence.add(f"{record}/started.json", {"at": job.now.isoformat(), "changes": changes})
    job.terraform("apply", "-no-color", "current.tfplan")
    if guardrails.RETIREMENT_STARTED:
        # Phase 9: the original IDs of each retired application just deleted, for its restore.
        lifecycle.record_retired(job, found)
    if activations:
        # Only now does a certificate this release made exist, with a thumbprint to name.
        job.activate(activations)
        if left := unconfirmed_activations(job):
            raise PipelineError("not confirmed: " + "; ".join(saml.summary(c) for c in left))
    if provisioning:
        # After Terraform, so that the application is as its file says before Entra uses it.
        job.provision(provisioning, read)
        if left := unconfirmed_provisioning(job):
            raise PipelineError(
                "not confirmed: " + "; ".join(synchronization.summary(c) for c in left)
            )
    if packaged and package_changes:
        # After Terraform and provisioning, so that each application is as its file says.
        journal: list[dict] = []
        try:
            job.make_packages(packaged, journal.append)
        finally:
            # Every request and Entra's answer, even when one is refused part way through.
            job.evidence.add(f"{record}/packages.json", journal)
        if left := unconfirmed_packages(job):
            raise PipelineError("not confirmed: " + "; ".join(packages.summary(c) for c in left))
    job.evidence.add(f"{record}/finished.json", {"digest": job.env["DEPLOY_DIGEST"]})
    lines = deploy_lines(found, activations, provisioning, package_changes)
    report(job.env, f"Deployed to {job.environment}", lines)


def refuse_unsafe_grants(
    job: Job, state: grants.State, granted: agents.Grants | None = None
) -> None:
    """Checked again just before granting, so a grant CI should have refused is still refused.

    The allowlist is enforced by the identity that grants, so it cannot stop a compromised job;
    Phase 8 reports any grant with no matching approval.
    """
    tiers, _ = guardrails.allowlist_tiers(job.repo.policies["permission-allowlist"])
    environment = job.repo.policies["protected-objects"]["environments"][job.environment]
    protected = {item["id"] for item in environment}
    own = set(job.manifest["clientIds"].values())
    deploy = [job.manifest["deployObjectId"]]
    problems = []
    for item in state.changes:
        if item["action"] == "grant" and (
            reason := guardrails.permission_problem(tiers, item["permission"], item["type"])
        ):
            problems.append(f"{item['key']}: {reason}")
    for key in sorted({c["key"] for c in state.changes}):
        if (target := state.targets.get(key)) is None:
            problems.append(f"{key}: has no enterprise application to hold its grants")
            continue
        ids = {target.application_id, target.enterprise_id}
        if ids & protected or target.client_id in own:
            problems.append(f"{key}: is protected, or is one of the pipeline's identities")
        # Grants go only to an application the pipeline made and owns, never to one that has
        # taken over a key's note.
        if job.owners(target) != (deploy, deploy):
            problems.append(f"{key}: idac-deploy must be the only owner of both its objects")
    # Phase 10: the agent identity was found through a blueprint idac-agent alone owns, and the
    # tool's role goes only on the tool the pipeline made.
    if granted and any(c["action"] == "grant" for c in granted.changes):
        tool = job.repo.policies["agent-tools"]["application"]
        target = state.targets.get(tool)
        if target is None:
            problems.append(f"{tool}: has no enterprise application to give the agents' role on")
        elif target.enterprise_id != granted.resource or job.owners(target) != (deploy, deploy):
            problems.append(f"{tool}: idac-deploy must be the only owner of both its objects")
    if problems:
        raise PipelineError("refused: " + "; ".join(problems))


def refuse_other_targets(
    job: Job, state: grants.State, granted: agents.Grants | None = None
) -> None:
    """The approval covers each change and the objects it goes to, as the plan saw them.

    An application this release makes had no objects when the plan ran, so for it the plan
    recorded none, and refuse_unsafe_grants checks who owns the one found now. The same goes for
    an agent identity, from Phase 10, which the agent job makes before this job runs.
    """
    planned = json.loads(job.env.get("CONSENT_TARGETS") or "{}")
    bound = {key: "" if planned.get(key) == "" else ids for key, ids in state.bound().items()}
    if consent_digest(state, granted, bound, planned) != job.env["CONSENT_DIGEST"]:
        raise PipelineError(
            "the grants, the files, or the objects they go to changed after the plan. "
            "Run the plan again"
        )


def unconfirmed(job: Job) -> list[str]:
    """What is still to be granted or revoked, looking again for a while as Entra catches up."""
    for look in range(1, LOOKS + 1):
        state = job.grant_state()
        granted = job.agent_grants(state)
        left = [grants.summary(c) for c in state.changes]
        left += [agents.summary(c) for c in (granted.changes if granted else [])]
        if not left or look == LOOKS:
            return left
        sleep(LOOK_EVERY)
    return left


def consent(job: Job) -> None:
    refuse_old_plan(job)
    job.refuse_stale(job.evidence)
    state = job.grant_state()
    granted = job.agent_grants(state)
    refuse_other_targets(job, state, granted)
    refuse_unsafe_grants(job, state, granted)
    record = f"consents/{job.commit}/{job.run}"
    job.evidence.add(f"{record}/started.json", {"at": job.now.isoformat()})
    journal: list[dict] = []
    try:
        grants.apply(job.token(GRAPH), state, lambda e: journal.append(described(job.repo, e)))
        if granted and granted.changes:
            agents.apply_grants(job.graph(), granted, journal.append, job.now)
    finally:
        # Every request and Entra's answer, even when one is refused part way through.
        job.evidence.add(f"{record}/journal.json", journal)
    # Only reading the grants back proves them.
    if left := unconfirmed(job):
        raise PipelineError("not confirmed: " + "; ".join(left))
    job.evidence.add(f"{record}/finished.json", {"digest": job.env["CONSENT_DIGEST"]})
    lines = [grants.summary(c) for c in state.changes]
    lines += [agents.summary(c) for c in (granted.changes if granted else [])]
    report(job.env, f"Granted in {job.environment}", lines)


def policy(job: Job) -> None:
    refuse_old_plan(job)
    job.refuse_stale(job.evidence)
    job = replace(job, stack="policy")
    found = job.make_plan()
    if plan_rules.digest(found) != job.env["POLICY_DIGEST"]:
        raise PipelineError("the tenant or the policies changed after the plan. Run the plan again")
    refuse_unsafe_policies(job, found)
    record = f"policies/{job.commit}/{job.run}"
    job.evidence.add(f"{record}/started.json", {"at": job.now.isoformat(), "changes": len(found)})
    job.terraform("apply", "-no-color", "current.tfplan")
    job.evidence.add(f"{record}/finished.json", {"digest": job.env["POLICY_DIGEST"]})
    report(job.env, f"Policies changed in {job.environment}", policy_lines(found))


def unconfirmed_agents(job: Job) -> list[dict]:
    """Agent changes still to make, looking again for a while as Entra catches up."""
    for look in range(1, LOOKS + 1):
        left = job.agent_state()
        if left is None or not left.changes or look == LOOKS:
            return left.changes if left else []
        sleep(LOOK_EVERY)
    return []


def agent(job: Job) -> None:
    """Phase 10: make and change each AI agent's objects, as idac-agent."""
    refuse_old_plan(job)
    job.refuse_stale(job.evidence)
    # Read again as this job's identity: the approval covers what the plan saw.
    state = job.agent_state()
    if state is None or state.digest != job.env["AGENT_DIGEST"]:
        raise PipelineError("the tenant or the agent files changed after the plan. Run it again")
    record = f"agents/{job.commit}/{job.run}"
    job.evidence.add(
        f"{record}/started.json", {"at": job.now.isoformat(), "changes": len(state.changes)}
    )
    journal: list[dict] = []
    try:
        agents.apply(job.graph(), state, journal.append, job.now)
    finally:
        # Every request and Entra's answer, even when one is refused part way through.
        job.evidence.add(f"{record}/journal.json", journal)
    # Only reading them back proves them.
    if left := unconfirmed_agents(job):
        raise PipelineError("not confirmed: " + "; ".join(agents.summary(c) for c in left))
    job.evidence.add(f"{record}/finished.json", {"digest": job.env["AGENT_DIGEST"]})
    report(
        job.env, f"Agents changed in {job.environment}", [agents.summary(c) for c in state.changes]
    )


def jobs_problem(env: Mapping[str, str]) -> str | None:
    """A job may be skipped only when the plan says it had nothing to do."""
    if env["PLAN_RESULT"] != "success":
        return f"the plan job ended as: {env['PLAN_RESULT']}"
    for name in ("deploy", "consent", "policy", "agent"):
        result = env[f"{name.upper()}_RESULT"]
        wanted = env[f"{name.upper()}_CHANGES"] == "true"
        if not (result == "success" or (result == "skipped" and not wanted)):
            return f"the {name} job ended as: {result}"
    return None


# A managed identity in the same tenant signs in with a token from this issuer.
ISSUER = "https://login.microsoftonline.com/{tenant}/v2.0"


def unexpected_trusts(found: list[dict], tenant: str, identity: str | None) -> list[dict]:
    """Every identity an application trusts except the managed identity its file names."""

    def expected(trust: dict) -> bool:
        return (
            identity is not None
            and trust.get("issuer") == ISSUER.format(tenant=tenant)
            and trust.get("subject") == identity
            and trust.get("audiences") == [signin.AUDIENCE]
        )

    return [t for t in found if not expected(t)]


def application_problems(app: dict, owners: list[str], trusts: int, deploy_id: str) -> list[str]:
    problems = []
    if app["signInAudience"] != "AzureADMyOrg":
        problems.append("accepts accounts from other tenants")
    if app["passwordCredentials"] or app["keyCredentials"]:
        problems.append("has a secret or certificate")
    if owners != [deploy_id]:
        problems.append("has an owner other than the pipeline")
    if trusts:
        problems.append("trusts an outside identity")
    return problems


# The tag that lists an enterprise application under Enterprise applications in the admin center.
LISTED = "WindowsAzureActiveDirectoryIntegratedApp"


def enterprise_problems(
    enterprise: dict,
    owners: list[str],
    deploy_id: str,
    certificates: dict[str, str] | None = None,
) -> list[str]:
    """certificates is a SAML application's signing certificates: each one's thumbprint, by its
    name in the file. Their credentials are the only ones its enterprise application may hold,
    and each must have all three. Any other application has none."""
    problems = []
    if owners != [deploy_id]:
        problems.append("its enterprise application has an owner other than the pipeline")
    if enterprise.get("appRoleAssignmentRequired") is not True:
        problems.append("its enterprise application lets people in without being given access")
    if LISTED not in (enterprise.get("tags") or []):
        problems.append("its enterprise application is not listed under Enterprise applications")
    if certificates is not None:
        problems += saml.credential_problems(enterprise, certificates)
    elif enterprise["passwordCredentials"] or enterprise["keyCredentials"]:
        problems.append("its enterprise application has a secret or certificate")
    return problems


def enterprise_applications(token: str, client_id: str) -> list[dict]:
    """An application's enterprise applications, looking again for a while if none shows yet."""
    where = urllib.parse.quote(f"appId eq '{client_id}'", safe="'")
    fields = "id,appRoleAssignmentRequired,passwordCredentials,keyCredentials,tags"
    for look in range(1, LOOKS + 1):
        found = graph_get(token, f"servicePrincipals?$filter={where}&$select={fields}")["value"]
        if found or look == LOOKS:
            return found
        sleep(LOOK_EVERY)
    return []


def visible_applications(job: Job, keys: set[str]) -> list[dict]:
    """List the applications, looking again for a while if an expected one is not there yet."""
    for look in range(1, LOOKS + 1):
        found = job.applications()
        notes = {a.get("notes") for a in found}
        if look == LOOKS or all(plan_rules.KEY_PREFIX + key in notes for key in keys):
            break
        sleep(LOOK_EVERY)
    return found


def check_applications(job: Job) -> tuple[list[tuple[str, str]], list[str], dict[str, dict]]:
    """Each active or retiring application as verify and the drift scan expect it: every
    problem, as its key and the reason; the lines to report; and the IDs of each application
    found as it should be. A retiring one, from Phase 9, is checked the same way until it goes."""
    signing = saml.wanted(job.repo)
    outputs = job.outputs() if signing else {}
    expected = {
        key
        for key, app in job.repo.applications.items()
        if app["lifecycle"] in ("active", "retiring")
    }
    found = visible_applications(job, expected)
    token, lines, problems = job.token(GRAPH), [], []

    def read(path: str) -> dict:
        return graph_get(token, f"applications/{path}")

    ids: dict[str, dict] = {}
    for key in sorted(expected):
        matches = [a for a in found if a.get("notes") == plan_rules.KEY_PREFIX + key]
        if len(matches) != 1:
            problems.append((key, f"expected one application, found {len(matches)}"))
            continue
        item = matches[0]["id"]
        settings = job.repo.applications[key]["environments"][job.environment]
        trusts = read(f"{item}/federatedIdentityCredentials")["value"]
        others = unexpected_trusts(
            trusts, job.manifest["tenantId"], settings.get("managedIdentity")
        )
        wrong = application_problems(
            read(f"{item}?$select=signInAudience,passwordCredentials,keyCredentials"),
            [o["id"] for o in read(f"{item}/owners?$select=id")["value"]],
            len(others),
            job.manifest["deployObjectId"],
        )
        client = matches[0]["appId"]
        enterprise = enterprise_applications(token, client)
        if len(enterprise) != 1:
            wrong.append(f"expected one enterprise application, found {len(enterprise)}")
        else:
            sp = enterprise[0]
            owners = graph_get(token, f"servicePrincipals/{sp['id']}/owners?$select=id")["value"]
            made = (outputs.get(key) or {}).get("signing_certificates") or {}
            wrong += enterprise_problems(
                sp,
                [o["id"] for o in owners],
                job.manifest["deployObjectId"],
                made if key in signing else None,
            )
            if key in signing:
                warnings, expired = saml.expiry(signing[key], job.now.date())
                wrong += expired
                lines += [f"{key}: warning: {w}" for w in warnings]
        problems += [(key, reason) for reason in wrong]
        if not wrong:
            lines.append(
                f"{key}: exists once, with no secrets and only the pipeline as owner; "
                "its enterprise application is listed and requires access to be given"
            )
            if trusts:
                lines.append(f"{key}: trusts only the managed identity its file names")
            if key in signing:
                active = signing[key]["active"]
                lines.append(
                    f"{key}: signs in with SAML, signing with certificate {active}, which "
                    f"expires on {signing[key]['expires'][active]}; it holds only the "
                    "credentials of the certificates its file lists"
                )
            # The same application has different IDs in each tenant. These are not secret.
            lines.append(f"{key}: application {item}, client {client}, enterprise {sp['id']}")
            ids[key] = {"application": item, "client": client, "enterprise": sp["id"]}
    return problems, lines, ids


def verify(job: Job) -> None:
    if problem := jobs_problem(job.env):
        raise PipelineError(problem)
    if left := job.make_plan():
        raise PipelineError("changes remain: " + "; ".join(plan_rules.summary(c) for c in left))
    policies = replace(job, stack="policy")
    if left := policies.make_plan():
        raise PipelineError("changes remain: " + "; ".join(policy_lines(left)))
    if pending := job.sign_on_changes():
        raise PipelineError("changes remain: " + "; ".join(saml.summary(c) for c in pending))
    provisioning, wrong, provisioned = job.provisioning()
    refuse_provisioning(wrong)
    if provisioning:
        raise PipelineError(
            "changes remain: " + "; ".join(synchronization.summary(c) for c in provisioning)
        )
    wrong_applications, lines, ids = check_applications(job)
    problems = [f"{key}: {reason}" for key, reason in wrong_applications]
    expected = {key for key, app in job.repo.applications.items() if app["lifecycle"] == "active"}
    # Only reading the grants back proves them, including that a revoked one is gone.
    state = job.grant_state()
    if state.changes:
        problems.append(
            "grants differ from the files: " + "; ".join(grants.summary(c) for c in state.changes)
        )
    for key in sorted(expected):
        granted = sorted(f"{p} ({k})" for k, p in state.found.get(key, grants.NOTHING).present())
        lines.append(f"{key}: granted {', '.join(granted) or 'no Graph permissions'}")
    for key, settings in synchronization.wanted(job.repo, job.environment).items():
        problems += synchronization.health(key, provisioned[key])
        lines.append(synchronization.describe(key, settings, provisioned[key]))
    # Only reading the packages back proves them.
    packaged = job.package_state()
    if packaged and packaged.changes:
        problems.append(
            "packages differ from the files: "
            + "; ".join(packages.summary(c) for c in packaged.changes)
        )
    for key, wanted in packages.wanted(job.repo, job.environment).items():
        lines.append(packages.describe(key, wanted))
    # Phase 10: only reading the agents back proves them, and their roles on the test tool.
    if agented := job.agent_state():
        granted = job.agent_grants(job.grant_state())
        left = agented.changes + (granted.changes if granted else [])
        if left:
            problems.append(
                "agents differ from the files: " + "; ".join(agents.summary(c) for c in left)
            )
        for key, want in agented.wanted.items():
            lines.append(agents.describe(key, want, agented.found[key]))
    for key, manifest in sorted(job.repo.conditional_access.items()):
        if state := manifest["environments"].get(job.environment):
            lines.append(f"{plan_rules.KEY_PREFIX}{key}: {state}")
    asked, wrong = ask_what_if(job, policies, {key: app["client"] for key, app in ids.items()})
    lines += asked
    problems += wrong
    if problems:
        raise PipelineError("; ".join(problems))
    # Phase 9: each retiring application's quarantine starts, or ends, only once verify passes.
    if guardrails.RETIREMENT_STARTED:
        lines += lifecycle.record(job, job.evidence)
    report(job.env, f"Verified {job.environment}", ["no changes remain", *lines])
    # The applications' own checks run next, in a job that cannot sign in, so they get the IDs.
    applications = json.dumps(ids, sort_keys=True, separators=(",", ":"))
    write_output(job.env, {"verified": "true", "applications": applications})


def ask_what_if(job: Job, policies: Job, clients: dict[str, str]) -> tuple[list[str], list[str]]:
    """Ask Entra which policies apply to each sign-in in policies/what-if.json, as idac-read.
    clients holds the client ID of each application verify found as it should be."""
    scenarios = what_if.scenarios(job.repo, job.environment)
    if not scenarios:
        return [], []
    ids, ask = policies.outputs(), job.graph()
    evaluated = what_if.present(job.repo, job.environment)
    lines, problems = [], []
    for scenario in scenarios:
        app = scenario["application"]
        client = app if what_if.CLIENT_ID.match(app) else clients.get(app)
        if client is None:
            continue  # Verify already fails for this application.
        user = job.manifest["users"][scenario["user"]]
        answer = ask(
            "POST", "identity/conditionalAccess/evaluate", what_if.request(scenario, user, client)
        )
        line, problem = what_if.compare(scenario, answer["value"], ids, evaluated)
        lines.append(line)
        problems += [problem] if problem else []
    return lines, problems


STEPS = {
    "plan": (plan, "read"),
    "deploy": (deploy, "deploy"),
    "consent": (consent, "consent"),
    "policy": (policy, "policy"),
    "agent": (agent, "agent"),
    "verify": (verify, "read"),
}


def run(root: Path, repo: Repository, step: str, environment: str, env=os.environ) -> int:
    action, identity = STEPS[step]
    try:
        action(Job(root, repo, environment, identity, env))
    except (PipelineError, RuntimeError, OSError) as error:
        print(f"STOPPED  {error}")
        return 1
    return 0
