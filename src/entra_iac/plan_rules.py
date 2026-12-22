"""Rules for a Terraform plan. They run before approval and again just before applying."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date

# Only these may be created or changed. Add a type when a phase needs it.
MANAGED_TYPES = {
    "azuread_application",
    "azuread_service_principal",
    # Phase 3: an application trusts the managed identity its file names.
    "azuread_application_federated_identity_credential",
    # Phase 4: the certificates a SAML application's answers are signed with.
    "azuread_service_principal_token_signing_certificate",
}
APPLICATION_TYPES = {"azuread_application", "azuread_service_principal"}
# Phase 6: the only type the policy stack manages.
POLICY_TYPE = "azuread_conditional_access_policy"
KEY_PREFIX = "idac:"
# Terraform first names an application made from a template this way, and renames it in a
# second step. One with this name was left behind by a run that stopped in between.
HALF_MADE = "TERRAFORM_INSTANTIATE_"
KEY = re.compile(r'\["([^"]+)"\]')


def key_of(change: dict) -> str:
    """The key in a Terraform address: x in module.application["x"]."""
    found = KEY.search(change["address"])
    return found.group(1) if found else change["address"]


def changes(plan: dict) -> list[dict]:
    """Every real change, in a stable order, with nothing that varies between two equal plans."""
    found = []
    for item in plan.get("resource_changes", []):
        change = item["change"]
        importing = (change.get("importing") or {}).get("id")
        if item["mode"] != "managed" or (change["actions"] == ["no-op"] and not importing):
            continue
        found.append(
            {
                "address": item["address"],
                "type": item["type"],
                "actions": change["actions"],
                "before": change.get("before"),
                "after": change.get("after"),
                "unknown": change.get("after_unknown"),
                "importing": importing,
            }
        )
    return sorted(found, key=lambda c: c["address"])


def digest(found: list[dict]) -> str:
    text = json.dumps(found, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def action(change: dict) -> str:
    if "delete" in change["actions"]:
        return "replace" if "create" in change["actions"] else "delete"
    if change["importing"]:
        return "adopt"
    return change["actions"][0]


def changed_fields(change: dict) -> list[str]:
    """The names of the fields a change sets to something else, never their values."""
    before, after = change["before"] or {}, change["after"] or {}
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def summary(change: dict) -> str:
    """Safe for a public log: the resource, the action, and field names, but never values."""
    fields = changed_fields(change)
    detail = f" ({', '.join(fields)})" if action(change) in ("update", "adopt") and fields else ""
    return f"{action(change)} {change['address']}{detail}"


def object_id(change: dict) -> str | None:
    """The Entra ID of what a change touches. A trust has a credential ID instead, and a
    signing certificate the key ID Terraform records for it, which is its verifying key's."""
    before = change["before"] or {}
    return before.get("object_id") or before.get("credential_id") or before.get("key_id")


def check(
    found: list[dict],
    environment: str,
    stack: str,
    policies: dict,
    existing: list[dict],
    deploy_object_id: str,
    today: date,
    retired: frozenset[str] = frozenset(),
) -> list[str]:
    """Return every reason to refuse. "existing" is every application now in the tenant.
    "retired" holds the retired applications whose quarantine has passed here, from Phase 9: a
    plan may delete what belongs to them, once the plan job has checked the rest."""
    problems = []
    protected = {i["id"] for i in policies["protected-objects"]["environments"][environment]}
    for change in found:
        where, what = change["address"], action(change)
        if change["type"] not in MANAGED_TYPES:
            problems.append(f"{where}: the pipeline does not manage {change['type']}")
            continue
        if object_id(change) in protected:
            problems.append(f"{where}: the object is protected")
        if (change["after"] or {}).get("password"):
            problems.append(f"{where}: would create a password")
        if what == "delete" and key_of(change) in retired:
            continue
        if what in ("delete", "replace"):
            problems += _removal(change, environment, stack, policies, today)
        elif what == "create" and change["type"] == "azuread_application":
            # Entra allows only one enterprise application per application, so only the
            # application itself can be made twice.
            problems += _duplicate(change, existing)
        elif what == "adopt":
            before = change["before"] or {}
            if before.get("notes") != (change["after"] or {}).get("notes"):
                problems.append(f"{where}: the application to adopt has a different key")
            if before.get("owners") != [deploy_object_id]:
                problems.append(f"{where}: the application to adopt has a different owner")
    return problems


def check_policies(
    found: list[dict], environment: str, policies: dict, emergency: str | None, today: date
) -> list[str]:
    """Return every reason to refuse a plan of the policy stack. "emergency" is the ID of the
    tenant's emergency group, which every policy must exclude."""
    problems = []
    for change in found:
        where, what = change["address"], action(change)
        if change["type"] != POLICY_TYPE:
            problems.append(f"{where}: the policy stack manages only Conditional Access policies")
            continue
        after = change["after"] or {}
        if what in ("delete", "replace"):
            problems += _removal(change, environment, "policy", policies, today)
        if what in ("create", "replace") and after.get("state") == "enabled":
            problems.append(f"{where}: would create a policy already on. Start it in report-only")
        if what != "delete" and (emergency is None or emergency not in _excluded_groups(after)):
            problems.append(f"{where}: does not exclude the emergency group")
    return problems


def _excluded_groups(after: dict) -> list[str]:
    for conditions in after.get("conditions") or []:
        for users in conditions.get("users") or []:
            return users.get("excluded_groups") or []
    return []


def _removal(change: dict, environment: str, stack: str, policies: dict, today: date) -> list[str]:
    where, what = change["address"], action(change)
    if change["type"] in APPLICATION_TYPES:
        return [f"{where}: would {what} an application. Retire it through its lifecycle instead"]
    for entry in policies["approved-removals"]["removals"]:
        if (
            entry["environment"] == environment
            and entry["stack"] == stack
            and entry["address"] == where
            and entry["action"] == what
            and entry["objectId"] == object_id(change)
            and date.fromisoformat(entry["expires"]) >= today
        ):
            return []
    return [f"{where}: {what} was not approved in advance"]


def _duplicate(change: dict, existing: list[dict]) -> list[str]:
    """Entra allows two applications with the same name, so look before creating."""
    after = change["after"] or {}
    for app in existing:
        if app.get("notes") == after.get("notes") or app["displayName"] == after["display_name"]:
            return [
                f"{change['address']}: an application with this key or name already exists. "
                "See docs/runbooks/interrupted-release.md"
            ]
    # It cannot say which key a half-made application was for, so it stops every creation.
    for app in existing:
        if app["displayName"].startswith(HALF_MADE):
            return [
                f"{change['address']}: a run left a half-made application from a template, "
                f"{app['displayName']}. See docs/runbooks/interrupted-release.md"
            ]
    return []
