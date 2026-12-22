"""Host the sample web app in one tenant's own subscription. An administrator runs this.

The app is a test fixture, not part of the pipeline. It signs in as service-desk with a
user-assigned managed identity that service-desk trusts, so it needs no secret, and it reports
only whether Microsoft Graph allowed each of its calls. It runs on Azure Container Apps, from the
image .github/workflows/sample-image.yml builds, and scales to zero between calls, so it stays
within the free monthly allowance.

The app is also saml-demo's SAML page, which trusts the certificates its settings name. This sets
them to saml-demo's own, active or not, so run it again after saml-demo gains or loses one, as
docs/runbooks/rotate-a-saml-certificate.md says.

Entra provisions accounts into the app. They are kept in one table, in a storage account of the
app's own: the app faces the public, so it has nothing in the account that holds the pipeline's
state. Its identity may read and write that table, and nothing else in storage.

Each step first shows what it would do. Nothing changes without --apply.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from entra_iac.bootstrap import (
    LOCATION,
    NOT_FOUND,
    BootstrapError,
    Shell,
    Target,
    account_command,
    account_safe,
    agent_ids,
    application_client_id,
    find_target,
)
from entra_iac.repository import load
from entra_iac.saml import identifier

KEY = "service-desk"
SAML_KEY = "saml-demo"  # Its SAML page is part of the app.
SOURCE = Path("samples") / KEY
# Where sample-image.yml stores each image, under the commit it was built from.
IMAGE = "ghcr.io/billmath2/service-desk-sample"
PORT = 8000
CPU, MEMORY = 0.25, "0.5Gi"  # The smallest size Container Apps offers.
# The address of the app in each tenant, which the app's own check reads.
ADDRESSES = Path("checks") / KEY / "addresses.json"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
TABLE = "scim"  # Accounts, and the tokens Entra's provisioning service was given.
TABLE_ROLE = "Storage Table Data Contributor"
TABLE_API = "2023-05-01"


@dataclass(frozen=True)
class Names:
    group: str
    identity: str
    environment: str
    app: str
    account: str


def names(target: Target) -> Names:
    return Names(
        f"rg-idac-{target.environment}-sample",
        f"id-{KEY}",
        f"cae-idac-{target.environment}-sample",
        KEY,
        f"{target.account}app",
    )


@dataclass(frozen=True)
class Step:
    """Like a bootstrap step, but its command is worked out when it runs, so that it can use
    what the steps before it created."""

    label: str
    done: Callable[[], bool]
    command: Callable[[], tuple[str, ...]]


def client_id(shell: Shell, key: str = KEY) -> str:
    """An application's client ID in this tenant, found by its key, never by its name alone."""
    return application_client_id(shell, key)


def saml_thumbprints(shell: Shell) -> str:
    """saml-demo's signing certificates, active or not, by thumbprint: what its page trusts."""
    found = shell.az(
        "ad", "sp", "show", "--id", client_id(shell, SAML_KEY), "--query", "keyCredentials"
    )
    # Each certificate also has a signing key with the same thumbprint. Count each one once.
    thumbprints = {identifier(c) for c in found or [] if c.get("usage") == "Verify"} - {""}
    return ",".join(sorted(thumbprints)) or "(none yet)"


def tool_settings(shell: Shell, root: Path, environment: str, manifest: dict) -> str | None:
    """The test tool's settings, from Phase 10, or None in a tenant with no agent: the tool's
    client ID and role, what it offers, and each agent's tools and dates, by the application ID
    of its agent identity. Run this again after the agent's file changes them."""
    repo, _ = load(root)
    here = {k: a for k, a in sorted(repo.agents.items()) if environment in a["environments"]}
    if not here:
        return None
    catalogue = repo.policies["agent-tools"]
    found = {}
    for key, agent in here.items():
        if ids := agent_ids(shell, key, manifest["clientIds"]["agent"]):
            found[ids["identity"]] = {
                "key": key,
                "tools": agent["tools"],
                "reviewBy": agent["reviewBy"],
                "expires": agent["expires"],
            }
    settings = {
        "client": application_client_id(shell, catalogue["application"]),
        "role": catalogue["role"],
        "tools": {n: {"needsApproval": t["needsApproval"]} for n, t in catalogue["tools"].items()},
        "agents": found,
    }
    return json.dumps(settings, sort_keys=True, separators=(",", ":"))


def image(shell: Shell, root: Path) -> str:
    """The image of the last commit that changed the app. Only main's commits are built."""
    commit = shell.ok("git", "log", "-1", "--format=%H", "--", SOURCE.as_posix(), cwd=root)
    if not COMMIT.match(commit):
        raise BootstrapError("could not tell which commit last changed the sample app")
    return f"{IMAGE}:{commit}"


class Host:
    """What exists now in the tenant's subscription, read again each time it is asked."""

    def __init__(self, shell: Shell, target: Target) -> None:
        self.shell, self.target, self.n = shell, target, names(target)
        self.sub = ("--subscription", target.subscription_id)
        self.place = ("--resource-group", self.n.group, *self.sub)

    def group(self) -> bool:
        return self.shell.az("group", "exists", "--name", self.n.group, *self.sub) is True

    def identity(self) -> dict | None:
        if not self.group():
            return None
        return self.shell.az_or_none("identity", "show", "--name", self.n.identity, *self.place)

    def show(self, *args: str) -> dict | None:
        """Like az_or_none, but the Container Apps commands report a missing resource with a
        general error that names it, not with the CLI's usual exit code."""
        result = self.shell.run("az", *args, *self.place, "--only-show-errors", "-o", "json")
        if result.code == NOT_FOUND or "(ResourceNotFound)" in result.err:
            return None
        if result.code != 0:
            raise BootstrapError(f"az {' '.join(args[:3])} failed: {result.err}")
        return json.loads(result.out or "null")

    def environment(self) -> dict | None:
        if not self.group():
            return None
        return self.show("containerapp", "env", "show", "--name", self.n.environment)

    def app(self) -> dict | None:
        if not self.group():
            return None
        return self.show("containerapp", "show", "--name", self.n.app)

    def logs_off(self) -> bool:
        if (environment := self.environment()) is None:
            return False
        found = (environment.get("properties") or {}).get("appLogsConfiguration") or {}
        return found.get("destination") in (None, "none")

    def in_environment(self) -> bool:
        """The app runs in this setup's environment, not in one made by hand or for another."""
        found, wanted = self.app(), self.environment()
        if not (found and wanted):
            return False
        where = (found.get("properties") or {}).get("managedEnvironmentId") or ""
        return where.lower() == (wanted.get("id") or "").lower()

    def container(self) -> dict:
        found = self.app() or {}
        containers = (found.get("properties") or {}).get("template", {}).get("containers") or [{}]
        return containers[0]

    def account(self) -> dict | None:
        if not self.group():
            return None
        return self.shell.az_or_none(
            "storage", "account", "show", "--name", self.n.account, *self.place
        )

    @property
    def table_id(self) -> str:
        return (
            f"/subscriptions/{self.target.subscription_id}/resourceGroups/{self.n.group}"
            f"/providers/Microsoft.Storage/storageAccounts/{self.n.account}"
            f"/tableServices/default/tables/{TABLE}"
        )

    def table(self) -> bool:
        if self.account() is None:
            return False
        found = self.shell.az_or_none(
            *("resource", "show", "--ids", self.table_id, "--api-version", TABLE_API, *self.sub)
        )
        return found is not None

    def may_use_table(self) -> bool:
        """The role must be on this table itself. One given more widely is not counted."""
        if not self.table() or (mine := self.identity()) is None:
            return False
        found = self.shell.az(
            *("role", "assignment", "list", "--assignee", mine["principalId"]),
            *("--scope", self.table_id, "--role", TABLE_ROLE, *self.sub),
        )
        return bool(found)

    def address(self) -> str | None:
        ingress = ((self.app() or {}).get("properties") or {}).get("configuration", {})
        fqdn = (ingress.get("ingress") or {}).get("fqdn")
        return f"https://{fqdn}" if fqdn else None


def recorded(root: Path) -> dict:
    path = root / ADDRESSES
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def record(root: Path, environment: str, address: str) -> None:
    addresses = {**recorded(root), environment: address}
    text = json.dumps(dict(sorted(addresses.items())), indent=2) + "\n"
    (root / ADDRESSES).write_text(text, encoding="utf-8", newline="\n")


def refuse(message: str) -> tuple[str, ...]:
    """For a step that must not be put right automatically."""
    raise BootstrapError(message)


def sample_steps(
    host: Host,
    root: Path,
    client: str,
    wanted_image: str,
    saml_trusted: str,
    agent_tool: str | None = None,
) -> list[Step]:
    n, sub, place = host.n, host.sub, host.place
    app = ("--name", n.app, *place)

    def settings() -> dict[str, str]:
        found = host.identity()
        return {
            "IDAC_TENANT_ID": host.target.tenant_id,
            "IDAC_CLIENT_ID": client,
            "IDAC_IDENTITY_CLIENT_ID": found["clientId"] if found else "(not created yet)",
            "IDAC_SAML_THUMBPRINTS": saml_trusted,
            "IDAC_SCIM_TABLE": f"https://{n.account}.table.core.windows.net/{TABLE}",
            # Phase 10: the test tool opens only in a tenant with an agent.
            **({"IDAC_AGENT_TOOL": agent_tool} if agent_tool else {}),
        }

    def settings_ready() -> bool:
        found = {e.get("name"): e.get("value") for e in host.container().get("env") or []}
        return all(found.get(k) == v for k, v in settings().items())

    def sized() -> bool:
        found = host.app() or {}
        scale = (found.get("properties") or {}).get("template", {}).get("scale") or {}
        resources = host.container().get("resources") or {}
        return (
            scale.get("minReplicas") == 0
            and scale.get("maxReplicas") == 1
            and float(resources.get("cpu") or 0) == CPU
            and resources.get("memory") == MEMORY
        )

    def reachable() -> bool:
        found = ((host.app() or {}).get("properties") or {}).get("configuration", {})
        ingress = found.get("ingress") or {}
        return (
            ingress.get("external") is True
            and ingress.get("targetPort") == PORT
            and ingress.get("allowInsecure") is False
        )

    def identity_assigned() -> bool:
        if (found := host.app()) is None or (mine := host.identity()) is None:
            return False
        assigned = (found.get("identity") or {}).get("userAssignedIdentities") or {}
        return any(key.lower() == mine["id"].lower() for key in assigned)

    def identity_id() -> str:
        return (host.identity() or {}).get("id", "")

    def provider(namespace: str) -> Step:
        return Step(
            f"turn on {namespace} for the subscription",
            lambda: (
                host.shell.az("provider", "show", "--namespace", namespace, *sub)[
                    "registrationState"
                ]
                == "Registered"
            ),
            lambda: ("provider", "register", "--namespace", namespace, "--wait", *sub),
        )

    return [
        provider("Microsoft.App"),
        provider("Microsoft.ManagedIdentity"),
        provider("Microsoft.Storage"),
        Step(
            f"resource group {n.group}",
            host.group,
            lambda: ("group", "create", "--name", n.group, "--location", LOCATION, *sub),
        ),
        Step(
            f"managed identity {n.identity}, which may sign in as {KEY} and as nothing else",
            lambda: host.identity() is not None,
            lambda: ("identity", "create", "--name", n.identity, "--location", LOCATION, *place),
        ),
        Step(
            f"storage account {n.account} for the app (private, sign-in only, no access keys)",
            lambda: account_safe(n.account, host.account()),
            lambda: account_command(n.account, *place),
        ),
        Step(
            f"table {TABLE}, for the accounts Entra provisions",
            host.table,
            lambda: (
                *("resource", "create", "--id", host.table_id, "--api-version", TABLE_API),
                *("--properties", "{}", *sub),
            ),
        ),
        Step(
            f"{n.identity} may read and write that table, and nothing else in storage",
            host.may_use_table,
            lambda: (
                *("role", "assignment", "create", "--role", TABLE_ROLE),
                *("--assignee-object-id", (host.identity() or {}).get("principalId", "")),
                *("--assignee-principal-type", "ServicePrincipal", "--scope", host.table_id, *sub),
            ),
        ),
        Step(
            f"Container Apps environment {n.environment}",
            lambda: host.environment() is not None,
            lambda: (
                *("containerapp", "env", "create", "--name", n.environment),
                *("--location", LOCATION, "--logs-destination", "none", *place),
            ),
        ),
        Step(
            "the environment keeps no logs",
            host.logs_off,
            lambda: (
                *("containerapp", "env", "update", "--name", n.environment),
                *("--logs-destination", "none", *place),
            ),
        ),
        Step(
            f"container app {n.app}, running as {n.identity}",
            lambda: host.app() is not None,
            lambda: (
                *("containerapp", "create", *app, "--environment", n.environment),
                *("--image", wanted_image, "--user-assigned", identity_id()),
                *("--ingress", "external", "--target-port", str(PORT)),
                *("--min-replicas", "0", "--max-replicas", "1"),
                *("--cpu", str(CPU), "--memory", MEMORY, "--env-vars"),
                *(f"{k}={v}" for k, v in settings().items()),
            ),
        ),
        Step(
            f"it runs in {n.environment}",
            host.in_environment,
            lambda: refuse(
                f"the container app {n.app} runs in another environment. Delete it, and run "
                "this step again"
            ),
        ),
        Step(
            f"it runs {wanted_image}",
            lambda: host.container().get("image") == wanted_image,
            lambda: ("containerapp", "update", *app, "--image", wanted_image),
        ),
        Step(
            "its settings: this tenant, service-desk's client ID, the identity's, the saml-demo "
            "certificates its SAML page trusts, and the accounts' table",
            settings_ready,
            lambda: (
                *("containerapp", "update", *app, "--set-env-vars"),
                *(f"{k}={v}" for k, v in settings().items()),
            ),
        ),
        Step(
            "it scales to zero between calls, at the smallest size",
            sized,
            lambda: (
                *("containerapp", "update", *app, "--min-replicas", "0", "--max-replicas", "1"),
                *("--cpu", str(CPU), "--memory", MEMORY),
            ),
        ),
        Step(
            f"it runs as {n.identity}",
            identity_assigned,
            lambda: ("containerapp", "identity", "assign", *app, "--user-assigned", identity_id()),
        ),
        Step(
            f"it is reachable from outside, over HTTPS only, on port {PORT}",
            reachable,
            lambda: (
                *("containerapp", "ingress", "enable", *app, "--type", "external"),
                *("--target-port", str(PORT), "--allow-insecure", "false"),
            ),
        ),
    ]


def make(host: Host, steps: list[Step], apply: bool) -> int:
    """Create what is missing, in order. Return the number of steps still to do."""
    missing = 0
    for step in steps:
        if step.done():
            print(f"  ready   {step.label}")
        elif apply:
            host.shell.ok("az", *step.command(), "--only-show-errors", "-o", "none")
            if not step.done():
                raise BootstrapError(f"created, but not confirmed: {step.label}")
            print(f"  created {step.label}")
        else:
            missing += 1
            print(f"  missing {step.label}")
    return missing


def run(root: Path, manifest: dict, environment: str, apply: bool) -> int:
    shell = Shell()
    try:
        target = find_target(shell, environment, manifest)
        print(f"{environment}: {manifest['customDomain']} ({target.tenant_id})")
        host = Host(shell, target)
        steps = sample_steps(
            host,
            root,
            client_id(shell),
            image(shell, root),
            saml_thumbprints(shell),
            tool_settings(shell, root, environment, manifest),
        )
        make(host, steps, apply)
        if address := host.address():
            if recorded(root).get(environment) != address and apply:
                record(root, environment, address)
                print(f"  recorded {address} in {ADDRESSES.as_posix()}")
            print(f"  address {address}/graph-access")
        if identity := host.identity():
            print(
                f'  record  "managedIdentity": "{identity["principalId"]}" under '
                f"environments.{environment} in applications/{KEY}.json"
            )
    except BootstrapError as error:
        print(f"STOPPED  {error}")
        return 1
    if not apply:
        print("\nThis was a preview. Nothing was changed. Add --apply to make the changes.")
    return 0
