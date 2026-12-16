"""Connect Entra's provisioning to the sample app in one tenant. An administrator runs this.

Entra signs in to the app's SCIM endpoint with a client identifier and a secret, and gets a token
that lasts an hour. This makes the secret, gives the app its hash, checks that the two work
together, and only then saves them in service-desk-scim's provisioning settings. Entra holds the
only copy of the secret and never shows it. This script never prints it, writes it to a file, or
passes it to another program.

Entra replaces all of these settings on every save, so one that is left out is lost. The scope and
the limit on deletions are therefore saved here, with the secret. The pipeline checks them, and
could not save them without it.

Nothing is provisioned by this alone: that needs a job, which the pipeline makes and starts.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
import urllib.parse

from entra_iac import signin
from entra_iac.bootstrap import BootstrapError, Shell, find_target
from entra_iac.pipeline import GRAPH
from entra_iac.sample_app import Host, client_id

KEY = "service-desk-scim"  # Also the client identifier the app expects.
TEMPLATE = "scim"  # Entra's provisioning template for an application it has no connector for.
HIDDEN = "Oauth2ClientSecret"  # The setting Entra keeps the secret in, and never shows.
# Only assigned users, and a limit on how many accounts Entra may delete before it stops.
SCOPE = {"SyncAll": "false"}
DELETIONS = {"Enabled": False, "DeleteThresholdEnabled": True, "DeleteThresholdValue": 2}
NOTIFY = "SyncNotificationSettings"  # Where Entra keeps the limit on deletions, as JSON.
TRIES, PAUSE = 30, 10  # How often, and how many seconds apart, the app is asked if it is ready.
sleep = time.sleep  # Replaced in tests.


class Connection:
    """What the app and Entra hold now, read again each time it is asked."""

    def __init__(self, host: Host) -> None:
        shell, self.host = host.shell, host
        if (address := host.address()) is None:
            raise BootstrapError(
                f"there is no sample app yet. Run: bootstrap {host.target.environment} sample-app"
            )
        self.wanted = {
            "BaseAddress": f"{address}/scim",
            "Oauth2TokenExchangeUri": f"{address}/scim/token",
            "Oauth2ClientId": KEY,
            **SCOPE,
        }
        found = shell.az("ad", "sp", "show", "--id", client_id(shell, KEY), "--query", "id")
        self.graph = f"{GRAPH}/v1.0/servicePrincipals/{found}/synchronization"
        self.token = shell.az(
            *("account", "get-access-token", "--subscription", host.target.subscription_id),
            *("--resource-type", "ms-graph", "--query", "accessToken"),
        )

    def ask(self, method: str, path: str, body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        try:
            status, answer = signin.call(
                method, f"{self.graph}/{path}", self.token, data, Content_Type="application/json"
            )
        except OSError:
            raise BootstrapError("Microsoft Graph did not answer. Run this again") from None
        told = json.loads(answer or b"{}")
        if status >= 400:
            error = told.get("error") or {}
            reason = (error.get("innerError") or {}).get("message") or error.get("message")
            raise BootstrapError(f"Entra answered HTTP {status}: {' '.join(str(reason).split())}")
        return told

    def problem(self) -> str | None:
        """What is missing or wrong, or None if the connection works as it should."""
        held = {e.get("name"): e.get("value") for e in self.host.container().get("env") or []}
        if held.get("IDAC_SCIM_CLIENT") != KEY or not held.get("IDAC_SCIM_SECRET_HASH"):
            return "the app has no secret to expect"
        saved = {s["key"]: s.get("value") for s in self.ask("GET", "secrets").get("value", [])}
        if not saved.get(HIDDEN):  # Entra shows only that there is one.
            return "Entra has no secret to present"
        limit = json.loads(saved.get(NOTIFY) or "{}")
        wrong = [name for name, value in self.wanted.items() if saved.get(name) != value]
        wrong += [name for name, value in DELETIONS.items() if limit.get(name) != value]
        if wrong:
            return f"Entra has other settings for {', '.join(wrong)}"
        try:
            # The app scales to zero. Wake it first, or a slow start looks like a failed test.
            signin.call("GET", self.wanted["BaseAddress"])
            self.test({"useSavedCredentials": True})
        except (BootstrapError, OSError) as error:
            return f"the connection test failed. {error}"
        return None

    def test(self, credentials: dict) -> None:
        """Entra's own test: it gets a token from the app, and looks for someone not there."""
        self.ask("POST", "jobs/validateCredentials", {"templateId": TEMPLATE, **credentials})

    def make(self) -> None:
        """A new secret, for both sides. Nothing is saved in Entra unless its test passes."""
        secret = secrets.token_urlsafe(32)
        settings = {
            "IDAC_SCIM_CLIENT": KEY,
            "IDAC_SCIM_SECRET_HASH": hashlib.sha256(secret.encode()).hexdigest(),
        }
        self.host.shell.ok(
            *("az", "containerapp", "update", "--name", self.host.n.app, *self.host.place),
            *("--set-env-vars", *(f"{k}={v}" for k, v in settings.items())),
            *("--only-show-errors", "-o", "none"),
        )
        print("  set     the app expects a new secret, and refuses any other")
        self.wait_for_app(secret)
        values = {**self.wanted, HIDDEN: secret}
        credentials = [{"key": k, "value": v} for k, v in values.items() if k not in SCOPE]
        try:
            self.test({"credentials": credentials})
        except BootstrapError as error:
            raise BootstrapError(
                f"the connection test failed, so nothing was saved in Entra. {error}"
            ) from None
        print("  passed  Entra's connection test")
        values[NOTIFY] = json.dumps(DELETIONS)
        self.ask("PUT", "secrets", {"value": [{"key": k, "value": v} for k, v in values.items()]})
        if problem := self.problem():
            raise BootstrapError(f"saved, but not confirmed: {problem}")
        print("  set     Entra's settings, read back and tested again")

    def wait_for_app(self, secret: str) -> None:
        """The app restarts with its new settings. It is ready when it takes the new secret."""
        form = {"grant_type": "client_credentials", "client_id": KEY, "client_secret": secret}
        data = urllib.parse.urlencode(form).encode()
        for attempt in range(TRIES):
            if attempt:
                sleep(PAUSE)
            try:
                if signin.call("POST", self.wanted["Oauth2TokenExchangeUri"], data=data)[0] == 200:
                    return
            except OSError:
                pass  # It is starting.
        raise BootstrapError(
            "the app does not take its new secret, so nothing was saved in Entra. "
            "Check that it runs, then run this again"
        )


def run(manifest: dict, environment: str, apply: bool, new_secret: bool) -> int:
    shell = Shell()
    label = f"Entra provisions into the sample app as {KEY}"
    try:
        target = find_target(shell, environment, manifest)
        print(f"{environment}: {manifest['customDomain']} ({target.tenant_id})")
        connection = Connection(Host(shell, target))
        problem = connection.problem()
        if problem is None and not new_secret:
            print(f"  ready   {label}")
        elif apply:
            connection.make()
            print(f"  ready   {label}")
        else:
            print(f"  missing {label}: {problem or 'a new secret was asked for'}")
    except BootstrapError as error:
        print(f"STOPPED  {error}")
        return 1
    if not apply:
        print("\nThis was a preview. Nothing was changed. Add --apply to make the changes.")
    return 0
