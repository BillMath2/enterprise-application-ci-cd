"""Host the sample web app in one tenant's own subscription. An administrator runs this.

The app is a test fixture, not part of the pipeline. It signs in as service-desk with a
user-assigned managed identity that service-desk trusts, so it needs no secret, and it reports
only whether Microsoft Graph allowed each of its calls. It runs on App Service's free plan.

Each step first shows what it would do. Nothing changes without --apply.
"""

from __future__ import annotations

import hashlib
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from entra_iac.bootstrap import LOCATION, BootstrapError, Shell, Target, find_target

KEY = "service-desk"
CODE = Path("samples") / KEY / "app.py"
RUNTIME = "PYTHON:3.12"
STARTUP = "python app.py"


@dataclass(frozen=True)
class Names:
    group: str
    identity: str
    plan: str
    site: str

    @property
    def host(self) -> str:
        # checks/service-desk/graph-access.py works out the same address.
        return f"{self.site}.azurewebsites.net"


def names(target: Target) -> Names:
    # Site names are shared by all of Azure, so part of the tenant ID makes this one unique.
    site = f"{KEY}-{target.environment}-{target.tenant_id[:8]}"
    return Names(f"rg-idac-{target.environment}-sample", f"id-{KEY}", f"asp-{KEY}", site)


@dataclass(frozen=True)
class Step:
    """Like a bootstrap step, but its command is worked out when it runs, so that it can use
    what the steps before it created."""

    label: str
    done: Callable[[], bool]
    command: Callable[[], tuple[str, ...]]


def client_id(shell: Shell) -> str:
    """service-desk's client ID in this tenant, found by its key, never by its name alone."""
    found = shell.az("ad", "app", "list", "--display-name", KEY, "--query", "[].{c:appId,n:notes}")
    matches = [a["c"] for a in found if a["n"] == f"idac:{KEY}"]
    if len(matches) != 1:
        raise BootstrapError(f"expected one {KEY} application in this tenant, found {len(matches)}")
    return matches[0]


def code_hash(root: Path) -> str:
    return hashlib.sha256((root / CODE).read_bytes()).hexdigest()


def package(root: Path, folder: Path) -> Path:
    path = folder / "app.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.write(root / CODE, "app.py")
    return path


class Host:
    """What exists now in the tenant's subscription, read again each time it is asked."""

    def __init__(self, shell: Shell, target: Target) -> None:
        self.shell, self.target, self.n = shell, target, names(target)
        self.sub = ("--subscription", target.subscription_id)
        self.place = ("--resource-group", self.n.group, *self.sub)
        self.site = ("--name", self.n.site, *self.place)

    def group(self) -> bool:
        return self.shell.az("group", "exists", "--name", self.n.group, *self.sub) is True

    def identity(self) -> dict | None:
        if not self.group():
            return None
        return self.shell.az_or_none("identity", "show", "--name", self.n.identity, *self.place)

    def plan(self) -> dict | None:
        if not self.group():
            return None
        return self.shell.az_or_none(
            "appservice", "plan", "show", "--name", self.n.plan, *self.place
        )

    def web(self) -> dict | None:
        if not self.group():
            return None
        return self.shell.az_or_none("webapp", "show", *self.site)

    def config(self) -> dict:
        return self.shell.az("webapp", "config", "show", *self.site) if self.web() else {}

    def settings(self) -> dict:
        if not self.web():
            return {}
        found = self.shell.az("webapp", "config", "appsettings", "list", *self.site)
        return {item["name"]: item["value"] for item in found}

    def passwords_allowed(self, kind: str) -> bool | None:
        if not self.web():
            return None
        found = self.shell.az(*self.credentials_policy(kind))
        return (found.get("properties") or {}).get("allow")

    def credentials_policy(self, kind: str, verb: str = "show") -> tuple[str, ...]:
        return (
            *("resource", verb, "--namespace", "Microsoft.Web", "--parent", f"sites/{self.n.site}"),
            *("--resource-type", "basicPublishingCredentialsPolicies", "--name", kind, *self.place),
        )


def sample_steps(host: Host, root: Path, client: str, zip_path: Path) -> list[Step]:
    n, sub, place, site = host.n, host.sub, host.place, host.site
    code = code_hash(root)

    def wanted_settings() -> dict[str, str]:
        found = host.identity()
        return {
            "IDAC_TENANT_ID": host.target.tenant_id,
            "IDAC_CLIENT_ID": client,
            "IDAC_IDENTITY_CLIENT_ID": found["clientId"] if found else "(not created yet)",
            # The app uses Python's standard library only, so there is nothing to build.
            "SCM_DO_BUILD_DURING_DEPLOYMENT": "false",
        }

    def identity_assigned() -> bool:
        if (web := host.web()) is None or (mine := host.identity()) is None:
            return False
        assigned = (web.get("identity") or {}).get("userAssignedIdentities") or {}
        return any(key.lower() == mine["id"].lower() for key in assigned)

    def hardened() -> bool:
        config = host.config()
        return (
            config.get("ftpsState") == "Disabled"
            and config.get("minTlsVersion") == "1.2"
            and config.get("appCommandLine") == STARTUP
        )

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

    def no_passwords(kind: str, label: str) -> Step:
        return Step(
            f"no password for {label}: publishing signs in with Entra ID",
            lambda: host.passwords_allowed(kind) is False,
            lambda: (*host.credentials_policy(kind, "update"), "--set", "properties.allow=false"),
        )

    return [
        provider("Microsoft.Web"),
        provider("Microsoft.ManagedIdentity"),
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
            f"App Service plan {n.plan} (Linux, free)",
            lambda: host.plan() is not None,
            lambda: (
                *("appservice", "plan", "create", "--name", n.plan, "--is-linux"),
                *("--sku", "F1", "--location", LOCATION, *place),
            ),
        ),
        Step(
            f"web app {n.host}",
            lambda: host.web() is not None,
            lambda: ("webapp", "create", "--plan", n.plan, "--runtime", RUNTIME, *site),
        ),
        no_passwords("scm", "deployments"),
        no_passwords("ftp", "FTP"),
        Step(
            "HTTPS only",
            lambda: (host.web() or {}).get("httpsOnly") is True,
            lambda: ("webapp", "update", "--https-only", "true", *site),
        ),
        Step(
            "TLS 1.2, no FTP, and the app's start command",
            hardened,
            lambda: (
                *("webapp", "config", "set", "--ftps-state", "Disabled"),
                *("--min-tls-version", "1.2", "--startup-file", STARTUP, *site),
            ),
        ),
        Step(
            f"the web app runs as {n.identity}",
            identity_assigned,
            lambda: (
                *("webapp", "identity", "assign", *site),
                *("--identities", (host.identity() or {}).get("id", "")),
            ),
        ),
        Step(
            "the app's settings: this tenant, service-desk's client ID, and the identity's",
            lambda: all(host.settings().get(k) == v for k, v in wanted_settings().items()),
            lambda: (
                *("webapp", "config", "appsettings", "set", *site, "--settings"),
                *(f"{k}={v}" for k, v in wanted_settings().items()),
            ),
        ),
        Step(
            f"the code in {CODE.as_posix()}",
            lambda: host.settings().get("IDAC_CODE") == code,
            lambda: ("webapp", "deploy", "--src-path", str(zip_path), "--type", "zip", *site),
        ),
        Step(
            "a record of which code is deployed",
            lambda: host.settings().get("IDAC_CODE") == code,
            lambda: (
                ("webapp", "config", "appsettings", "set", *site, "--settings")
                + (f"IDAC_CODE={code}",)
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
            # The code step is confirmed by the step after it, which records what was deployed.
            if not step.done() and not step.label.startswith("the code in"):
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
        client = client_id(shell)
        with tempfile.TemporaryDirectory(prefix="idac-") as temp:
            make(host, sample_steps(host, root, client, package(root, Path(temp))), apply)
        print(f"  address https://{host.n.host}/graph-access")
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
