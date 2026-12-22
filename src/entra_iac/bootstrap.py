"""Set up one tenant for the pipeline. An administrator runs this; the pipeline never does.

Each step first shows what it would do. Nothing changes without --apply.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from entra_iac.repository import load

LOCATION = "eastus"
CONTAINERS = ("state-bootstrap", "state-deploy", "state-policy", "evidence")
EVIDENCE_DAYS = 90
RECOVERY_DAYS = 30
NOT_FOUND = 3  # The exit code the Azure CLI uses when something does not exist.


class BootstrapError(Exception):
    """Something is not as expected, so nothing more is attempted."""


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str


class Shell:
    """Runs the Azure, GitHub, and Terraform command line tools."""

    def __init__(self) -> None:
        self._found: dict[str, list[str]] = {}

    def command(self, tool: str) -> list[str]:
        if tool not in self._found:
            path = shutil.which(tool)
            if path is None:
                raise BootstrapError(f'"{tool}" is not installed, or not on the PATH')
            self._found[tool] = [path]
            if tool == "az" and path.lower().endswith(".cmd"):
                # A .cmd file mangles brackets and quotes, so start the CLI's own Python instead.
                python = Path(path).parent.parent / "python.exe"
                self._found[tool] = [str(python), "-IBm", "azure.cli"]
        return self._found[tool]

    def run(
        self, tool: str, *args: str, env: dict | None = None, cwd: Path | None = None
    ) -> Result:
        done = subprocess.run(
            [*self.command(tool), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **(env or {})},
            cwd=cwd,
            check=False,
        )
        return Result(done.returncode, done.stdout.strip(), done.stderr.strip())

    def ok(self, tool: str, *args: str, **kwargs) -> str:
        result = self.run(tool, *args, **kwargs)
        if result.code != 0:
            raise BootstrapError(f"{tool} {' '.join(args[:3])} failed: {result.err or result.out}")
        return result.out

    def az(self, *args: str) -> object:
        return json.loads(self.ok("az", *args, "--only-show-errors", "-o", "json") or "null")

    def az_or_none(self, *args: str) -> object | None:
        """Return None only when Azure says the thing does not exist."""
        result = self.run("az", *args, "--only-show-errors", "-o", "json")
        if result.code == NOT_FOUND:
            return None
        if result.code != 0:
            raise BootstrapError(f"az {' '.join(args[:3])} failed: {result.err}")
        return json.loads(result.out or "null")


@dataclass(frozen=True)
class Target:
    environment: str
    tenant_id: str
    subscription_id: str

    @property
    def group(self) -> str:
        return f"rg-idac-{self.environment}"

    @property
    def account(self) -> str:
        # Storage names are shared by all of Azure, so part of the tenant ID makes this unique.
        return f"stidac{self.environment}{self.tenant_id[:8]}"

    @property
    def account_id(self) -> str:
        return (
            f"/subscriptions/{self.subscription_id}/resourceGroups/{self.group}"
            f"/providers/Microsoft.Storage/storageAccounts/{self.account}"
        )

    def container_id(self, name: str) -> str:
        return f"{self.account_id}/blobServices/default/containers/{name}"


def find_target(shell: Shell, environment: str, manifest: dict) -> Target:
    """Match the tenant in the manifest to the one subscription that belongs to it."""
    tenant = manifest["tenantId"]
    found = [
        a
        for a in shell.az("account", "list", "--all")
        if a["tenantId"] == tenant and a["id"] != tenant and a["state"] == "Enabled"
    ]
    if len(found) != 1:
        raise BootstrapError(
            f"expected one active subscription in the {environment} tenant, found {len(found)}. "
            f"Sign in with: az login --tenant {tenant}"
        )
    target = Target(environment, tenant, found[0]["id"])
    # Terraform uses the CLI's current account, so make that this tenant's.
    shell.ok("az", "account", "set", "--subscription", target.subscription_id)
    if shell.az("account", "show")["tenantId"] != tenant:
        raise BootstrapError(f"the Azure CLI did not switch to the {environment} tenant")
    return target


# Storage


@dataclass(frozen=True)
class Step:
    label: str
    done: Callable[[], bool]
    command: tuple[str, ...]


ACCOUNT_SETTINGS = {
    "allowBlobPublicAccess": False,
    "allowSharedKeyAccess": False,
    "allowCrossTenantReplication": False,
    "enableHttpsTrafficOnly": True,
    "minimumTlsVersion": "TLS1_2",
}


def account_command(name: str, *place: str) -> tuple[str, ...]:
    """Make a storage account with the settings above."""
    return (
        *("storage", "account", "create", "--name", name, *place),
        *("--location", LOCATION, "--sku", "Standard_LRS", "--kind", "StorageV2"),
        *("--min-tls-version", "TLS1_2", "--https-only", "true"),
        *("--allow-blob-public-access", "false", "--allow-shared-key-access", "false"),
        *("--allow-cross-tenant-replication", "false"),
    )


def account_safe(name: str, found: dict | None) -> bool:
    """False if it does not exist. One with other settings is refused, never put right."""
    if found is None:
        return False
    if wrong := [k for k, v in ACCOUNT_SETTINGS.items() if found.get(k) != v]:
        raise BootstrapError(f"{name} exists with unsafe settings: {', '.join(wrong)}")
    return True


def storage_steps(shell: Shell, target: Target, admin_id: str) -> list[Step]:
    sub = ("--subscription", target.subscription_id)
    place = ("--resource-group", target.group)

    def provider_ready() -> bool:
        found = shell.az("provider", "show", "--namespace", "Microsoft.Storage", *sub)
        return found["registrationState"] == "Registered"

    def account() -> dict | None:
        return shell.az_or_none(
            "storage", "account", "show", "--name", target.account, *place, *sub
        )

    def recovery_ready() -> bool:
        if account() is None:
            return False
        found = shell.az(
            *("storage", "account", "blob-service-properties", "show"),
            *("--account-name", target.account, *place, *sub),
        )
        kept = [found.get("deleteRetentionPolicy"), found.get("containerDeleteRetentionPolicy")]
        return bool(found.get("isVersioningEnabled")) and all(
            policy and policy.get("enabled") and policy.get("days") == RECOVERY_DAYS
            for policy in kept
        )

    def container(name: str) -> dict | None:
        if account() is None:
            return None
        return shell.az_or_none(
            *("storage", "container-rm", "show", "--name", name),
            *("--storage-account", target.account, *place, *sub),
        )

    def container_ready(name: str) -> bool:
        return container(name) is not None

    def evidence_locked() -> bool:
        if container("evidence") is None:
            return False
        found = shell.az(
            *("storage", "container", "immutability-policy", "show"),
            *("--account-name", target.account, "--container-name", "evidence", *place, *sub),
        )
        return bool(found) and found.get("immutabilityPeriodSinceCreationInDays") == EVIDENCE_DAYS

    def has_role(role: str, name: str) -> bool:
        if container(name) is None:
            return False
        found = shell.az(
            *("role", "assignment", "list", "--assignee", admin_id),
            *("--scope", target.container_id(name), "--role", role, *sub),
        )
        return bool(found)

    def grant(role: str, name: str) -> Step:
        return Step(
            f"give you the {role} role on {name}",
            lambda: has_role(role, name),
            (
                *("role", "assignment", "create", "--assignee-object-id", admin_id),
                *("--assignee-principal-type", "User", "--role", role),
                *("--scope", target.container_id(name), *sub),
            ),
        )

    return [
        Step(
            "turn on the Azure storage service for the subscription",
            provider_ready,
            ("provider", "register", "--namespace", "Microsoft.Storage", "--wait", *sub),
        ),
        Step(
            f"resource group {target.group}",
            lambda: shell.az("group", "exists", "--name", target.group, *sub) is True,
            ("group", "create", "--name", target.group, "--location", LOCATION, *sub),
        ),
        Step(
            f"storage account {target.account} (private, sign-in only, no access keys)",
            lambda: account_safe(target.account, account()),
            account_command(target.account, *place, *sub),
        ),
        Step(
            f"version history, and {RECOVERY_DAYS} days to recover anything deleted",
            recovery_ready,
            (
                *("storage", "account", "blob-service-properties", "update"),
                *("--account-name", target.account, *place, "--enable-versioning", "true"),
                *("--enable-delete-retention", "true"),
                *("--delete-retention-days", str(RECOVERY_DAYS)),
                *("--enable-container-delete-retention", "true"),
                *("--container-delete-retention-days", str(RECOVERY_DAYS), *sub),
            ),
        ),
        *(
            Step(
                f"container {name}",
                lambda name=name: container_ready(name),
                (
                    *("storage", "container-rm", "create", "--name", name),
                    *("--storage-account", target.account, *place, "--public-access", "off", *sub),
                ),
            )
            for name in CONTAINERS
        ),
        Step(
            f"evidence cannot be changed or deleted for {EVIDENCE_DAYS} days",
            evidence_locked,
            (
                *("storage", "container", "immutability-policy", "create"),
                *("--account-name", target.account, "--container-name", "evidence", *place),
                *("--period", str(EVIDENCE_DAYS), *sub),
            ),
        ),
        grant("Storage Blob Data Contributor", "state-bootstrap"),
        # For creating the first, empty states, and for repairs.
        grant("Storage Blob Data Contributor", "state-deploy"),
        grant("Storage Blob Data Contributor", "state-policy"),
        grant("Storage Blob Data Reader", "evidence"),
    ]


def storage(shell: Shell, target: Target, apply: bool) -> int:
    """Create what is missing. Return the number of steps still to do."""
    admin_id = shell.az("ad", "signed-in-user", "show")["id"]
    steps = storage_steps(shell, target, admin_id)
    missing = 0
    for step in steps:
        if step.done():
            print(f"  ready   {step.label}")
        elif apply:
            shell.ok("az", *step.command, "--only-show-errors", "-o", "none")
            print(f"  created {step.label}")
        else:
            missing += 1
            print(f"  missing {step.label}")
    if apply and (failed := [s.label for s in steps if not s.done()]):
        raise BootstrapError(f"created, but not confirmed: {'; '.join(failed)}")
    return missing


# Identities


def subject_prefix(shell: Shell, repository: str) -> str:
    path = f"repos/{repository}/actions/oidc/customization/sub"
    found = json.loads(shell.ok("gh", "api", path))
    if not (found.get("use_default") and found.get("use_immutable_subject")):
        raise BootstrapError("GitHub is not using its default sign-in format with permanent IDs")
    return found["sub_claim_prefix"]


def terraform_init(shell: Shell, folder: Path, env: dict, backend: list[str]) -> None:
    for attempt in range(1, 11):
        result = shell.run(
            *("terraform", "init", "-input=false", "-no-color", *backend), env=env, cwd=folder
        )
        if result.code == 0:
            return
        # A new storage role can take a few minutes to work.
        if "AuthorizationPermissionMismatch" not in result.err or attempt == 10:
            raise BootstrapError(f"terraform init failed: {result.err}")
        time.sleep(30)


# Each stack keeps its state in its own container, as <stack>.tfstate.
STACKS = {"deploy": "deployment state", "policy": "policy state"}


def first_state(shell: Shell, target: Target, root: Path, apply: bool) -> None:
    """Create each stack's empty state.

    Terraform creates a missing state file even when it only plans, and idac-read may not write.
    """
    if not shell.az("group", "exists", "--name", target.group):
        for label in STACKS.values():
            print(f"  missing empty {label}")
        return

    def exists(stack: str) -> bool:
        account = ("--account-name", target.account, "--auth-mode", "login")
        blob = ("--container-name", f"state-{stack}", "--name", f"{stack}.tfstate")
        return shell.az("storage", "blob", "exists", *account, *blob)["exists"]

    if not apply:
        for stack, label in STACKS.items():
            try:
                print(f"  ready   {label}" if exists(stack) else f"  missing empty {label}")
            except BootstrapError:
                print(f"  unknown {label}. Apply the storage step first, to get access to it")
        return
    # Terraform leaves an existing state alone, and waits here for a new role to start working.
    with tempfile.TemporaryDirectory(prefix="idac-") as temp:
        work = Path(temp) / "terraform"
        shutil.copytree(root / "terraform", work, ignore=shutil.ignore_patterns(".terraform"))
        backend = [
            f"-backend-config=storage_account_name={target.account}",
            f"-backend-config=tenant_id={target.tenant_id}",
        ]
        for stack in STACKS:
            terraform_init(shell, work / "stacks" / stack, {"ARM_USE_CLI": "true"}, backend)
    for stack, label in STACKS.items():
        if not exists(stack):
            raise BootstrapError(f"the {label} was not created")
        print(f"  ready   {label}")


def refuse_deletions(plan: dict) -> None:
    doomed = [
        change["address"]
        for change in plan.get("resource_changes", [])
        if "delete" in change["change"]["actions"]
    ]
    if doomed:
        raise BootstrapError(f"the plan would delete or replace: {', '.join(doomed)}")


def identities(
    shell: Shell,
    target: Target,
    root: Path,
    repository: str,
    apply: bool,
    ask=input,
    has_catalog: bool = False,
    has_agent: bool = False,
) -> dict | None:
    """Plan the pipeline identities and, if confirmed, create them. Return their IDs.

    From Phase 7, a tenant that records a catalog lets idac-read read its access packages. From
    Phase 10, a tenant with an AI agent gets idac-agent, and idac-read may read the agent.
    """
    source = root / "bootstrap" / "terraform"
    env = {
        "ARM_USE_CLI": "true",
        "TF_IN_AUTOMATION": "true",
        "TF_VAR_environment": target.environment,
        "TF_VAR_tenant_id": target.tenant_id,
        "TF_VAR_subscription_id": target.subscription_id,
        "TF_VAR_storage_account_id": target.account_id,
        "TF_VAR_github_subject_prefix": subject_prefix(shell, repository),
        "TF_VAR_has_catalog": "true" if has_catalog else "false",
        "TF_VAR_has_agent": "true" if has_agent else "false",
    }
    with tempfile.TemporaryDirectory(prefix="idac-") as temp:
        work = Path(temp) / "terraform"
        shutil.copytree(source, work, ignore=shutil.ignore_patterns(".terraform", "tests"))
        ready = shell.az("group", "exists", "--name", target.group)
        if ready:
            backend = [
                f"-backend-config=storage_account_name={target.account}",
                f"-backend-config=tenant_id={target.tenant_id}",
            ]
        elif apply:
            raise BootstrapError("run the storage step first")
        else:
            print("  The storage does not exist yet, so this preview assumes nothing is there.")
            (work / "override.tf").write_text('terraform {\n  backend "local" {}\n}\n')
            backend = []

        def terraform(*args: str) -> str:
            return shell.ok("terraform", *args, env=env, cwd=work)

        terraform_init(shell, work, env, backend)
        terraform("plan", "-input=false", "-no-color", "-out=tfplan")
        plan = json.loads(terraform("show", "-json", "tfplan"))
        refuse_deletions(plan)
        changes = [
            (c["change"]["actions"][0], c["address"])
            for c in plan.get("resource_changes", [])
            if c["mode"] == "managed" and c["change"]["actions"] != ["no-op"]
        ]
        for action, address in changes:
            print(f"  {action:7} {address}")
        if not changes:
            print("  ready   no changes")
        if not apply:
            return None
        if changes:
            answer = ask(f'Type "{target.environment}" to make these changes: ')
            if answer.strip() != target.environment:
                raise BootstrapError("not confirmed, so nothing was changed")
            terraform("apply", "-input=false", "-no-color", "tfplan")
            print("  Done.")
        return {k: v["value"] for k, v in json.loads(terraform("output", "-json")).items()}


def record(root: Path, environment: str, ids: dict) -> None:
    path = root / "environments" / f"{environment}.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["deployObjectId"] = ids["deploy_object_id"]
    manifest["clientIds"] = dict(sorted(ids["client_ids"].items()))
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"  recorded the new IDs in environments/{environment}.json")


# Phase 10: what the AI agent signs in with, and the test tool it calls

GRAPH_URL = "https://graph.microsoft.com/v1.0"


def application_client_id(shell: Shell, key: str) -> str:
    """An application's client ID in this tenant, found by its key, never by its name alone."""
    found = shell.az("ad", "app", "list", "--display-name", key, "--query", "[].{c:appId,n:notes}")
    matches = [a["c"] for a in found if a["n"] == f"idac:{key}"]
    if len(matches) != 1:
        raise BootstrapError(f"expected one {key} application in this tenant, found {len(matches)}")
    return matches[0]


def agent_ids(shell: Shell, key: str, agent_client: str) -> dict | None:
    """The application IDs of an agent's blueprint and agent identity, or None until a release
    has made both. They are found as the pipeline finds them: the blueprint by its name, owned
    by idac-agent alone, and the one agent identity made from it."""

    def get(path: str) -> dict:
        return shell.az("rest", "--method", "get", "--url", f"{GRAPH_URL}/{path}")

    name = urllib.parse.quote(f"displayName eq '{key}'", safe="'")
    blueprints = [
        a
        for a in get(f"applications?$filter={name}&$select=id,appId")["value"]
        if a.get("@odata.type") == "#microsoft.graph.agentIdentityBlueprint"
    ]
    if not blueprints:
        return None
    owners = [o.get("appId") for o in get(f"applications/{blueprints[0]['id']}/owners")["value"]]
    if len(blueprints) > 1 or owners != [agent_client]:
        raise BootstrapError(f"{key}: expected one blueprint, owned by idac-agent alone")
    blueprint = blueprints[0]["appId"]
    identities = [
        s
        for s in get(f"servicePrincipals?$filter={name}&$select=id,appId")["value"]
        if s.get("@odata.type") == "#microsoft.graph.agentIdentity"
    ]
    if not identities:
        return None
    path = f"servicePrincipals/{identities[0]['id']}/microsoft.graph.agentIdentity"
    made_from = get(f"{path}?$select=agentIdentityBlueprintId").get("agentIdentityBlueprintId")
    if len(identities) > 1 or made_from != blueprint:
        raise BootstrapError(f"{key}: expected one agent identity, made from its blueprint")
    return {"blueprint": blueprint, "identity": identities[0]["appId"]}


def agent_runs(shell: Shell, target: Target, manifest: dict, root: Path) -> dict[str, dict]:
    """The variables of each agent's own GitHub environment, <env>-run-<key>, for each agent a
    release has made in this tenant. The agent's runs need no approval: the test tool decides
    what each call may do."""
    repo, _ = load(root)
    here = sorted(k for k, a in repo.agents.items() if target.environment in a["environments"])
    if not here:
        return {}
    catalogue = repo.policies["agent-tools"]
    tool = application_client_id(shell, catalogue["application"])
    addresses = root / "checks" / "service-desk" / "addresses.json"
    address = json.loads(addresses.read_text(encoding="utf-8")).get(target.environment, "")
    runs = {}
    for key in here:
        ids = agent_ids(shell, key, manifest["clientIds"]["agent"])
        if ids is None:
            print(f"  {key} is not made yet. Run this again after the release that makes it.")
            continue
        runs[f"{target.environment}-run-{key}"] = {
            "AZURE_TENANT_ID": target.tenant_id,
            "BLUEPRINT_CLIENT_ID": ids["blueprint"],
            "AGENT_CLIENT_ID": ids["identity"],
            "TOOL_CLIENT_ID": tool,
            "TOOL_URL": address,
        }
    return runs


# GitHub


IDENTITIES = ("read", "deploy", "consent", "policy")


def github_environments(
    target: Target, client_ids: dict, owner_id: int, runs: dict[str, dict] | None = None
) -> dict[str, dict]:
    """The settings each GitHub environment must have. idac-agent's, from Phase 10, exists only
    once the tenant records that identity, and each agent's own, in runs, once it is made."""
    agent = [(f"{target.environment}-agent", "agent", target.environment == "prod")]
    pipeline = {
        name: {
            "reviewers": [{"type": "User", "id": owner_id}] if approval else [],
            "variables": {
                "AZURE_TENANT_ID": target.tenant_id,
                "AZURE_CLIENT_ID": client_ids[identity],
                "STATE_STORAGE_ACCOUNT": target.account,
            },
        }
        for name, identity, approval in (
            (f"{target.environment}-read", "read", False),
            (target.environment, "deploy", target.environment == "prod"),
            # Granting permissions is approved in Test too, as a rehearsal for Prod.
            (f"{target.environment}-consent", "consent", target.environment != "dev"),
            # Changing Conditional Access is approved in Test too. Dev's cutover is approved by
            # adding a reviewer on GitHub for that release only.
            (f"{target.environment}-policy", "policy", target.environment != "dev"),
            # Making and changing an agent's identity is approved in Prod, as a deploy is.
            *(agent if "agent" in client_ids else []),
        )
    }
    return {
        **pipeline,
        **{name: {"reviewers": [], "variables": v} for name, v in (runs or {}).items()},
    }


def github(
    shell: Shell,
    target: Target,
    manifest: dict,
    repository: str,
    apply: bool,
    root: Path | None = None,
) -> None:
    client_ids = manifest.get("clientIds") or {}
    if missing := [i for i in IDENTITIES if i not in client_ids]:
        if apply:
            raise BootstrapError(f"run the identities step first: no {', '.join(missing)}")
        client_ids = {i: client_ids.get(i, "(not created yet)") for i in IDENTITIES}
    owner_id = json.loads(shell.ok("gh", "api", f"repos/{repository}"))["owner"]["id"]
    runs = agent_runs(shell, target, manifest, root) if root and "agent" in client_ids else {}
    for name, wanted in github_environments(target, client_ids, owner_id, runs).items():
        approval = "needs your approval, with no bypass" if wanted["reviewers"] else "no approval"
        verb = "setting" if apply else "would set"
        print(f"  {verb} environment {name}: main branch only, {approval}")
        for key, value in wanted["variables"].items():
            print(f"            {key} = {value}")
        if not apply:
            continue
        path = f"repos/{repository}/environments/{name}"
        body = {
            "prevent_self_review": False,
            # Otherwise an administrator can skip the approval.
            "can_admins_bypass": False,
            "reviewers": wanted["reviewers"],
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            },
        }
        with tempfile.TemporaryDirectory(prefix="idac-") as temp:
            file = Path(temp) / "body.json"
            file.write_text(json.dumps(body), encoding="utf-8")
            shell.ok("gh", "api", "-X", "PUT", path, "--input", str(file))
        policies = f"{path}/deployment-branch-policies"
        branches = json.loads(shell.ok("gh", "api", policies))["branch_policies"]
        if not any(b["name"] == "main" for b in branches):
            shell.ok("gh", "api", "-X", "POST", policies, "-f", "name=main", "-f", "type=branch")
        for key, value in wanted["variables"].items():
            shell.ok("gh", "variable", "set", key, "--env", name, "--body", value, "-R", repository)
        branches = json.loads(shell.ok("gh", "api", policies))["branch_policies"]
        if [(b["name"], b.get("type", "branch")) for b in branches] != [("main", "branch")]:
            raise BootstrapError(f"{name} accepts more than the main branch. Check it on GitHub.")
        if json.loads(shell.ok("gh", "api", path)).get("can_admins_bypass") is not False:
            raise BootstrapError(f"administrators can still bypass {name}. Check it on GitHub.")


# The tenant's own rule for applications


POLICY = "https://graph.microsoft.com/v1.0/policies/defaultAppManagementPolicy"
# Applications made before this keep working as they are, including Prod's sync application,
# which renews its own certificate. Everything the pipeline owns was made later.
RULES_FROM = "2026-12-10T00:00:00Z"
RULES = (
    ("passwordCredentials", "passwordAddition", None, "no new client secrets"),
    ("passwordCredentials", "symmetricKeyAddition", None, "no new symmetric keys"),
    ("keyCredentials", "asymmetricKeyLifetime", "P365D", "certificates last a year at most"),
)
# Each rule is set the same way for applications and for enterprise applications, which is
# what the admin center expects. Otherwise it shows the rule but will not let anyone edit it.
TARGETS = ("applicationRestrictions", "servicePrincipalRestrictions")


def seconds(duration: str | None) -> float | None:
    """An ISO 8601 duration such as P365D, so that two spellings of one length compare equal."""
    if duration is None:
        return None
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?)?", duration)
    if not match:
        return -1.0
    days, hours, minutes, secs = (float(x or 0) for x in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + secs


def moment(text: str | None) -> datetime | None:
    """A time from Graph, which may add fractions of a second."""
    try:
        return datetime.fromisoformat(re.sub(r"\.\d+", "", text or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def in_force(policy: dict, kind: str, name: str, lifetime: str | None) -> bool:
    """True only if the rule is on, exactly as wanted, for both kinds of object."""

    def matches(rule: dict) -> bool:
        return (
            rule.get("state", "enabled") == "enabled"
            and seconds(rule.get("maxLifetime")) == seconds(lifetime)
            and moment(rule.get("restrictForAppsCreatedAfterDateTime")) == moment(RULES_FROM)
        )

    found = [
        [r for r in (policy.get(target) or {}).get(kind) or [] if r.get("restrictionType") == name]
        for target in TARGETS
    ]
    return policy.get("isEnabled") is True and all(
        len(rules) == 1 and matches(rules[0]) for rules in found
    )


def wanted_restrictions(policy: dict) -> dict:
    """Ours replace any of the same type. Every other restriction is sent back unchanged."""
    body: dict[str, dict] = {}
    for target in TARGETS:
        found = policy.get(target) or {}
        body[target] = {}
        for kind in ("passwordCredentials", "keyCredentials"):
            ours = {name for k, name, _, _ in RULES if k == kind}
            kept = [r for r in found.get(kind) or [] if r.get("restrictionType") not in ours]
            body[target][kind] = kept + [
                {
                    "restrictionType": name,
                    "state": "enabled",
                    "maxLifetime": lifetime,
                    "restrictForAppsCreatedAfterDateTime": RULES_FROM,
                }
                for k, name, lifetime, _ in RULES
                if k == kind
            ]
    return body


def app_policy(shell: Shell, apply: bool) -> None:
    """Entra itself refuses new client secrets, even from an administrator or a pipeline."""
    before = shell.az("rest", "--method", "GET", "--url", POLICY)
    missing = [rule for rule in RULES if not in_force(before, *rule[:3])]
    for rule in RULES:
        print(f"  {'missing' if rule in missing else 'ready  '} {rule[3]} ({rule[1]})")
    print(f"          each for applications and enterprise apps made after {RULES_FROM}")
    print("  kept    every other restriction, as it is")
    if not (apply and missing):
        return
    body = {"isEnabled": True, **wanted_restrictions(before)}
    with tempfile.TemporaryDirectory(prefix="idac-") as temp:
        file = Path(temp) / "body.json"
        file.write_text(json.dumps(body), encoding="utf-8")
        shell.ok(
            *("az", "rest", "--method", "PATCH", "--url", POLICY),
            *("--headers", "Content-Type=application/json", "--body", f"@{file}"),
        )
    after = shell.az("rest", "--method", "GET", "--url", POLICY)
    if failed := [rule[3] for rule in RULES if not in_force(after, *rule[:3])]:
        raise BootstrapError(f"set, but not confirmed: {'; '.join(failed)}")
    # Microsoft sets a rule for identifier URIs itself. Leaving it out of the change must
    # not change its settings.
    old, new = (
        (p.get("applicationRestrictions") or {}).get("identifierUris") for p in (before, after)
    )
    if without_marker(old) != without_marker(new):
        raise BootstrapError(
            "the rule for identifier URIs changed. Compare it in the admin center "
            "(Enterprise apps > Application policies) with the evidence in the guide"
        )
    print("  set     and read back")
    if old != new:
        print(f"  note    the rule for identifier URIs is unchanged, but {MARKER} is now false")


# Entra's read-only record of whether Microsoft or an administrator last set a rule. Any change
# to the policy makes it false, even for a rule the change left out (found in Dev).
MARKER = "isStateSetByMicrosoft"


def without_marker(value: object) -> object:
    if isinstance(value, dict):
        return {k: without_marker(v) for k, v in value.items() if k != MARKER}
    return value


def run(root: Path, manifest: dict, environment: str, step: str, apply: bool) -> int:
    shell = Shell()
    try:
        target = find_target(shell, environment, manifest)
        print(f"{environment}: {manifest['customDomain']} ({target.tenant_id})")
        repository = json.loads(shell.ok("gh", "repo", "view", "--json", "nameWithOwner"))
        if step == "storage":
            storage(shell, target, apply)
        elif step == "identities":
            name, catalog = repository["nameWithOwner"], "catalogId" in manifest
            # From Phase 10: once an agent file lists the tenant, or it already records idac-agent.
            agent = "agent" in manifest.get("clientIds", {}) or any(
                environment in a["environments"] for a in load(root)[0].agents.values()
            )
            ids = identities(shell, target, root, name, apply, has_catalog=catalog, has_agent=agent)
            first_state(shell, target, root, apply)
            if ids:
                record(root, environment, ids)
        elif step == "app-policy":
            app_policy(shell, apply)
        else:
            github(shell, target, manifest, repository["nameWithOwner"], apply, root)
    except BootstrapError as error:
        print(f"STOPPED  {error}")
        return 1
    if not apply:
        print("\nThis was a preview. Nothing was changed. Add --apply to make the changes.")
    return 0
