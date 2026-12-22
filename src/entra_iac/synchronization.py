"""Provisioning: Entra keeps an application's accounts in step with its users, over SCIM.

An administrator connects each tenant first, with `entra-iac bootstrap <env> provisioning`.
Entra replaces every connection setting on each save, the secret included, and only that script
holds the secret, so the pipeline never saves them. It checks them, makes the job, sets which
attributes the job sends, tests the connection, and only then starts the job. Entra would start
a job whose connection test had just failed, so this order is kept here.

An application's file lists the user attributes to send, each with its source as Entra's
template writes it, and names each tenant's endpoint where provisioning is on. The pipeline keeps
those of the template's mappings and removes the rest: it never writes a mapping of its own.
Groups are never provisioned. Where provisioning is off, including for any application made from
the non-gallery template whose file has no provisioning at all, the pipeline makes no job, and
pauses any that runs.

Logs are public, so messages name keys and attributes, never a person, a token, or a secret.
"""

from __future__ import annotations

import copy
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from entra_iac.repository import Repository

TEMPLATE = "scim"  # Entra's provisioning template for an application it has no connector for.
HIDDEN = "Oauth2ClientSecret"  # The setting Entra keeps the secret in, and never shows.
METHOD = "OAuth2ClientCredentialsGrant"  # How Entra signs in to the endpoint.
# Only assigned users, and a limit on how many accounts Entra may delete before it stops.
SCOPE = {"SyncAll": "false"}
DELETIONS = {"Enabled": False, "DeleteThresholdEnabled": True, "DeleteThresholdValue": 2}
NOTIFY = "SyncNotificationSettings"  # Where Entra keeps the limit on deletions, as JSON.
# True would leave an account enabled after its user loses access. Never saved, so false.
SKIP = "SkipOutOfScopeDeletions"
# Kept whatever the file says: accounts are matched on the template's matching attribute, and
# Entra disables an account through "active" when its user loses access.
DISABLES = "active"
CODE = re.compile(rb'"code"\s*:\s*"([A-Za-z_]{1,80})"')  # Entra's name for an error
USERS = "User"  # The object the template provisions users from.
RUNNING = "Active"  # A started job's schedule.
QUARANTINE = "Quarantine"  # Entra's state for a job it stopped after repeated failures.
TRIES, PAUSE = 6, 10  # The connection test: how often, and how many seconds apart.
sleep = time.sleep  # Replaced in tests.


class ProvisioningError(RuntimeError):
    """A reason to stop. The text is printed, so it must be safe to publish."""


class GraphError(ProvisioningError):
    """Microsoft Graph refused a request. Only the status and Entra's code are kept, because the
    rest of an answer could repeat what was sent."""

    def __init__(self, status: int, answer: bytes | None = None) -> None:
        self.status = status
        found = CODE.search(answer or b"")
        code = f" {found.group(1).decode()}" if found else ""
        super().__init__(f"Microsoft Graph answered HTTP {status}{code}")


# Sends one request to Microsoft Graph, at a path under /v1.0/, and returns the answer.
Ask = Callable[[str, str, dict | None], dict]
NEXT_FROM = "https://graph.microsoft.com/v1.0/"


def listed(ask: Ask, path: str) -> list[dict]:
    """Every page of a list. A refusal stops the reader, because it is not an empty list."""
    found, page = [], ask("GET", path)
    while True:
        found += page.get("value", [])
        if not (link := page.get("@odata.nextLink")):
            return found
        page = ask("GET", link.removeprefix(NEXT_FROM))


def wanted(repo: Repository, environment: str) -> dict[str, dict]:
    """Each active application made from the non-gallery template, which Entra can provision
    with: whether it is on here, its endpoint, and what it sends. One whose file has no
    provisioning is off, so that a job made by hand is still found."""
    found = {}
    for key, app in sorted(repo.applications.items()):
        if app["lifecycle"] != "active" or app["createdFrom"] != "nonGallery":
            continue
        endpoint = app["environments"][environment].get("provisioning")
        found[key] = {
            "on": endpoint is not None,
            "endpoint": endpoint,
            "users": (app.get("provisioning") or {}).get("users", {}),
            # Phase 9: restored from retired, so Entra brings its job back itself.
            "restored": "restore" in app["environments"][environment],
        }
    return found


def connection(key: str, endpoint: str) -> dict[str, str]:
    """The connection the setup script saves: Entra gets a token from the endpoint, with the
    application's key as its client identifier."""
    return {
        "AuthenticationType": METHOD,
        "BaseAddress": endpoint,
        "Oauth2TokenExchangeUri": f"{endpoint}/token",
        "Oauth2ClientId": key,
    }


@dataclass
class Found:
    """One application's provisioning in one tenant. Settings and schemas are read only where
    provisioning is on, and the job's schema only when there is exactly one job."""

    enterprise: str | None
    jobs: list[dict] = field(default_factory=list)
    settings: dict[str, str] = field(default_factory=dict)
    template: dict | None = None
    schema: dict | None = None

    @property
    def base(self) -> str:
        return f"servicePrincipals/{self.enterprise}/synchronization"


def read(ask: Ask, enterprise: str | None, on: bool) -> Found:
    if enterprise is None:
        return Found(None)
    found = Found(enterprise)
    found.jobs = ask("GET", f"{found.base}/jobs", None)["value"]
    if on:
        saved = ask("GET", f"{found.base}/secrets", None).get("value", [])
        found.settings = {s["key"]: s.get("value") for s in saved}
        found.template = ask("GET", f"{found.base}/templates/{TEMPLATE}/schema", None)
        if len(found.jobs) == 1:
            found.schema = ask("GET", f"{found.base}/jobs/{found.jobs[0]['id']}/schema", None)
    return found


def skips(settings: dict) -> bool:
    """Whether Entra would leave an account enabled after its user loses access."""
    return str(settings.get(SKIP) or "false").lower() != "false"


def settings_problems(settings: dict[str, str], environment: str, key: str, endpoint: str) -> list:
    """What the setup script saves, and the pipeline only checks. Values are never shown."""
    fix = f"An administrator saves them: entra-iac bootstrap {environment} provisioning --apply"
    if not settings.get(HIDDEN):  # Entra shows only that there is one.
        return [f"Entra has no secret to connect with. {fix}"]
    problems = []
    if settings.get("SyncAll") != SCOPE["SyncAll"]:
        problems.append("it would provision every user, not only those given access")
    if skips(settings):
        problems.append("it would leave accounts enabled after their users lose access")
    try:
        limit = json.loads(settings.get(NOTIFY) or "{}")
    except ValueError:
        limit = {}
    if not isinstance(limit, dict) or any(
        limit.get(name) != value for name, value in DELETIONS.items() if name != "Enabled"
    ):
        problems.append(f"its limit on deletions is not {DELETIONS['DeleteThresholdValue']}")
    wrong = sorted(n for n, v in connection(key, endpoint).items() if settings.get(n) != v)
    if wrong:
        problems.append(f"its saved {', '.join(wrong)} differ from what its file names")
    return [f"{problem}. {fix}" for problem in problems]


def rule(schema: dict) -> dict:
    """The template has one rule, which maps both users and groups."""
    rules = schema.get("synchronizationRules") or []
    if len(rules) != 1:
        raise ProvisioningError(f"a provisioning schema has {len(rules)} rules, not one")
    return rules[0]


def user_mapping(schema: dict) -> dict:
    found = [m for m in rule(schema)["objectMappings"] if m["sourceObjectName"] == USERS]
    if len(found) != 1:
        raise ProvisioningError(f"a provisioning schema maps users {len(found)} times, not once")
    return found[0]


def mapping_problems(template: dict, users: dict[str, str]) -> list[str]:
    """The file may keep the template's mappings, but not write one of its own."""
    defaults = {a["targetAttributeName"]: a for a in user_mapping(template)["attributeMappings"]}
    problems = []
    for target, expression in users.items():
        if target not in defaults:
            problems.append(f"the provisioning template has no mapping to {target}")
        # The template's own source is not shown: a constant in it could name a person.
        elif source_of(defaults[target]) != expression:
            problems.append(f"the provisioning template uses a different source for {target}")
    matching = [t for t, a in defaults.items() if a.get("matchingPriority")]
    for target in sorted({*matching, DISABLES} - set(users)):
        why = (
            "accounts are matched on it"
            if target in matching
            else "Entra disables accounts with it"
        )
        problems.append(f"the file must keep {target}: {why}")
    return problems


def source_of(mapping: dict) -> str | None:
    return (mapping.get("source") or {}).get("expression")


def edit(schema: dict, template: dict, users: dict[str, str]) -> dict:
    """A job's schema as the file wants it: users with only the template's mappings that the
    file lists, and every other object, groups among them, turned off."""
    result = copy.deepcopy({k: v for k, v in schema.items() if "@odata" not in k})
    default = user_mapping(template)
    for mapping in rule(result)["objectMappings"]:
        if mapping["sourceObjectName"] != USERS:
            mapping["enabled"] = False
            continue
        mapping.update(
            enabled=True,
            flowTypes=default.get("flowTypes"),
            scope=default.get("scope"),
            attributeMappings=[
                copy.deepcopy(a)
                for a in default["attributeMappings"]
                if a["targetAttributeName"] in users
            ],
        )
    return result


def shape(schema: dict) -> dict:
    """What is compared: each object on or off, and for users what is sent and when."""
    found = {}
    for mapping in rule(schema)["objectMappings"]:
        entry: dict = {"enabled": mapping.get("enabled")}
        if mapping["sourceObjectName"] == USERS:
            entry |= {
                "flowTypes": mapping.get("flowTypes"),
                "scope": mapping.get("scope"),
                "attributes": {
                    a["targetAttributeName"]: [
                        source_of(a),
                        a.get("matchingPriority"),
                        a.get("flowType"),
                        a.get("flowBehavior"),
                        a.get("defaultValue") or "",
                    ]
                    for a in mapping["attributeMappings"]
                },
            }
        found[mapping["sourceObjectName"]] = entry
    return found


def running(found: Found) -> list[dict]:
    return [j for j in found.jobs if (j.get("schedule") or {}).get("state") == RUNNING]


def changes(key: str, settings: dict, found: Found, environment: str) -> tuple[list, list]:
    """What to change, and why it cannot be: both empty when the tenant matches the file.

    Each change names the objects it acts on and, for mappings, everything the job will send,
    so that the approval of a plan covers exactly what deploy does."""
    target = {"key": key, "enterprise": found.enterprise}
    if not settings["on"]:
        jobs = [j["id"] for j in running(found)]
        return ([{**target, "provision": "pause", "jobs": jobs}] if jobs else []), []
    if found.enterprise is None:
        return [], [f"has no enterprise application to provision with yet in {environment}"]
    if settings.get("restored") and not found.jobs:
        # Entra restores a job, with its settings, from 40 minutes to a day after its
        # application. Making a second one would leave two, so wait for it.
        return [], []
    problems = settings_problems(found.settings, environment, key, settings["endpoint"])
    problems += mapping_problems(found.template or {}, settings["users"])
    if len(found.jobs) > 1:
        problems.append(f"has {len(found.jobs)} provisioning jobs, and must have one")
    if any(j.get("templateId") != TEMPLATE for j in found.jobs):
        problems.append(f"has a provisioning job not made from the {TEMPLATE} template")
    if problems:
        return [], problems
    template = found.template or {}
    if not found.jobs:
        # Entra makes a job's schema from the template.
        sends = shape(edit(template, template, settings["users"]))
        return [
            {**target, "provision": "make"},
            {**target, "provision": "map", "job": None, "sends": sends},
            {**target, "provision": "start", "job": None},
        ], []
    job, schema, todo = found.jobs[0]["id"], found.schema or {}, []
    sends = shape(edit(schema, template, settings["users"]))
    if shape(schema) != sends:
        todo.append({**target, "provision": "map", "job": job, "sends": sends})
    if not running(found):
        todo.append({**target, "provision": "start", "job": job})
    return todo, []


def summary(change: dict) -> str:
    action = change["provision"]
    if action == "map":
        count = len(change["sends"][USERS]["attributes"])
        what = f"send only the {count} user attributes its file lists, and no groups"
    else:
        what = {
            "make": "make its job, not started",
            "start": "test the connection, then start the job",
            "pause": "pause its job, because provisioning is off here",
        }[action]
    return f"provision {change['key']}: {what}"


def health(key: str, found: Found) -> list[str]:
    """Problems that only an administrator can resolve. Verify reports them."""
    return [
        f"{key}: its provisioning job is in quarantine; Entra's reason is in the job's status"
        for j in found.jobs
        if (j.get("status") or {}).get("code") == QUARANTINE
    ]


def describe(key: str, settings: dict, found: Found) -> str:
    """One line for verify, once nothing remains to change."""
    if not settings["on"]:
        return f"{key}: provisioning is off here; " + (
            "its job is paused" if found.jobs else "it has no job"
        )
    if not found.jobs:
        return f"{key}: restored, and waiting for Entra to bring back its provisioning job"
    job = found.jobs[0]
    matched = sorted(
        a["targetAttributeName"]
        for a in user_mapping(found.schema or {})["attributeMappings"]
        if a.get("matchingPriority")
    )
    every = (job.get("schedule") or {}).get("interval", "?")
    return (
        f"{key}: provisions only users given access, sending {len(settings['users'])} attributes "
        f"and no groups, matched on {', '.join(matched)}; its job runs ({every}) and stops above "
        f"{DELETIONS['DeleteThresholdValue']} deletions"
    )


def apply(ask: Ask, found: Found, todo: list[dict], users: dict[str, str]) -> None:
    """Make the changes, in the order changes() gives them, to the objects they name. A job this
    release makes has no ID in the plan, so the changes after "make" act on the one made."""
    made = None
    for change in todo:
        base = f"servicePrincipals/{change['enterprise']}/synchronization"
        job, action = change.get("job") or made, change["provision"]
        if action == "make":
            made = ask("POST", f"{base}/jobs", {"templateId": TEMPLATE})["id"]
        elif action == "map":
            schema = edit(ask("GET", f"{base}/jobs/{job}/schema", None), found.template, users)
            if shape(schema) != change["sends"]:
                raise ProvisioningError(
                    f"{change['key']}: the job would send something other than the plan said"
                )
            ask("PUT", f"{base}/jobs/{job}/schema", schema)
        elif action == "start":
            test(ask, base)
            ask("POST", f"{base}/jobs/{job}/start", None)
        elif action == "pause":
            for item in change["jobs"]:
                ask("POST", f"{base}/jobs/{item}/pause", None)


def test(ask: Ask, base: str) -> None:
    """Entra's own test of the saved connection. It changes nothing, so it can be tried again.

    The app scales to zero, so a first failure can be a slow start. It is tried again when Entra
    says the test failed (HTTP 400), or does not answer in time because it is waiting for the app
    to start (found in Dev). Any other refusal stops at once."""
    for attempt in range(1, TRIES + 1):
        try:
            ask(
                "POST",
                f"{base}/jobs/validateCredentials",
                {"templateId": TEMPLATE, "useSavedCredentials": True},
            )
            return
        except GraphError as error:
            if error.status != 400 or attempt == TRIES:
                raise ProvisioningError(
                    f"the connection test failed, so the job was not started: {error}"
                ) from None
        except OSError:
            if attempt == TRIES:
                raise ProvisioningError(
                    "the connection test did not finish, so the job was not started: "
                    "Microsoft Graph did not answer in time"
                ) from None
        sleep(PAUSE)
