"""Provisioning: Entra keeps an application's accounts in step with its users, over SCIM.

An administrator connects each tenant first, with `entra-iac bootstrap <env> provisioning`.
Entra replaces every connection setting on each save, the secret included, and only that script
holds the secret, so the pipeline never saves them. It checks them, makes the job, sets which
attributes the job sends, tests the connection, and only then starts the job. Entra would start
a job whose connection test had just failed, so this order is kept here.

An application's file lists the user attributes to send, each with its source as Entra's
template writes it. The pipeline keeps those of the template's mappings and removes the rest: it
never writes a mapping of its own. Groups are never provisioned. Where a tenant has provisioning
off, the pipeline makes no job, and pauses any that runs.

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
# Only assigned users, and a limit on how many accounts Entra may delete before it stops.
SCOPE = {"SyncAll": "false"}
DELETIONS = {"Enabled": False, "DeleteThresholdEnabled": True, "DeleteThresholdValue": 2}
NOTIFY = "SyncNotificationSettings"  # Where Entra keeps the limit on deletions, as JSON.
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


def wanted(repo: Repository, environment: str) -> dict[str, dict]:
    """Each active application with provisioning: whether it is on here, and what it sends."""
    return {
        key: {
            "on": app["environments"][environment].get("provisioning", False),
            "users": app["provisioning"]["users"],
        }
        for key, app in sorted(repo.applications.items())
        if app["lifecycle"] == "active" and "provisioning" in app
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


def settings_problems(settings: dict[str, str], environment: str) -> list[str]:
    """What the setup script saves, and the pipeline only checks."""
    if not settings.get(HIDDEN):  # Entra shows only that there is one.
        return [
            "Entra has no secret to connect with. An administrator connects it first: "
            f"entra-iac bootstrap {environment} provisioning"
        ]
    problems = []
    if settings.get("SyncAll") != SCOPE["SyncAll"]:
        problems.append("it would provision every user, not only those given access")
    try:
        limit = json.loads(settings.get(NOTIFY) or "{}")
    except ValueError:
        limit = {}
    if any(limit.get(name) != value for name, value in DELETIONS.items() if name != "Enabled"):
        problems.append(
            f"its limit on deletions is not {DELETIONS['DeleteThresholdValue']}. An administrator "
            f"saves it again: entra-iac bootstrap {environment} provisioning --new-secret"
        )
    return problems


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
        elif (source := source_of(defaults[target])) != expression:
            problems.append(f"the provisioning template maps {target} from {source}, not that")
    matching = sorted(t for t, a in defaults.items() if a.get("matchingPriority"))
    if not set(matching) <= set(users):
        problems.append(f"accounts are matched on {', '.join(matching)}, so the file must keep it")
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
    """What to change, and why it cannot be: both empty when the tenant matches the file."""
    if not settings["on"]:
        return ([{"key": key, "provision": "pause"}] if running(found) else []), []
    if found.enterprise is None:
        return [], [f"has no enterprise application to provision with yet in {environment}"]
    problems = settings_problems(found.settings, environment)
    problems += mapping_problems(found.template or {}, settings["users"])
    if len(found.jobs) > 1:
        problems.append(f"has {len(found.jobs)} provisioning jobs, and must have one")
    if any(j.get("templateId") != TEMPLATE for j in found.jobs):
        problems.append(f"has a provisioning job not made from the {TEMPLATE} template")
    if problems:
        return [], problems
    users = dict(sorted(settings["users"].items()))
    mapping = {"key": key, "provision": "map", "attributes": users}
    if not found.jobs:
        return [{"key": key, "provision": "make"}, mapping, {"key": key, "provision": "start"}], []
    todo = []
    schema = found.schema or {}
    if shape(schema) != shape(edit(schema, found.template or {}, settings["users"])):
        todo.append(mapping)
    if not running(found):
        todo.append({"key": key, "provision": "start"})
    return todo, []


def summary(change: dict) -> str:
    what = {
        "make": "make its job, not started",
        "map": f"send only the {len(change.get('attributes', {}))} user attributes its file "
        "lists, and no groups",
        "start": "test the connection, then start the job",
        "pause": "pause its job, because provisioning is off here",
    }[change["provision"]]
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
    """Make the changes, in the order changes() gives them."""
    job = found.jobs[0]["id"] if len(found.jobs) == 1 else None
    for change in todo:
        action = change["provision"]
        if action == "make":
            job = ask("POST", f"{found.base}/jobs", {"templateId": TEMPLATE})["id"]
        elif action == "map":
            schema = ask("GET", f"{found.base}/jobs/{job}/schema", None)
            ask("PUT", f"{found.base}/jobs/{job}/schema", edit(schema, found.template, users))
        elif action == "start":
            test(ask, found)
            ask("POST", f"{found.base}/jobs/{job}/start", None)
        elif action == "pause":
            for item in running(found):
                ask("POST", f"{found.base}/jobs/{item['id']}/pause", None)


def test(ask: Ask, found: Found) -> None:
    """Entra's own test of the saved connection. The app scales to zero, so a first failure can
    be a slow start: the test is tried again, but only when Entra says it failed (HTTP 400)."""
    for attempt in range(1, TRIES + 1):
        try:
            ask(
                "POST",
                f"{found.base}/jobs/validateCredentials",
                {"templateId": TEMPLATE, "useSavedCredentials": True},
            )
            return
        except GraphError as error:
            if error.status != 400 or attempt == TRIES:
                raise ProvisioningError(
                    f"the connection test failed, so the job was not started: {error}"
                ) from None
        sleep(PAUSE)
