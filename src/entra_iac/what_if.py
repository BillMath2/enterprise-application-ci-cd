"""Which Conditional Access policies apply to a fixed set of sign-ins, as Entra's What If API
says. Verify asks about each sign-in in policies/what-if.json and compares the answer with the
policies the file expects. Report-only policies count, so the answer is known before any policy
is enforced, and the same sign-ins made by hand must show the same policies in the sign-in log."""

from __future__ import annotations

import re

from entra_iac.plan_rules import KEY_PREFIX
from entra_iac.repository import ENVIRONMENTS, Repository

FILE = "policies/what-if.json"
# A scenario names one of Microsoft's applications by its client ID, and one of ours by its key.
CLIENT_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# A policy that is off applies to no sign-in.
EVALUATED = ("report-only", "on")


def present(repo: Repository, environment: str) -> set[str]:
    """The policies this tenant evaluates, by key."""
    return {
        key
        for key, policy in repo.conditional_access.items()
        if policy["environments"].get(environment) in EVALUATED
    }


def scenarios(repo: Repository, environment: str) -> list[dict]:
    """The sign-ins to ask about in this tenant: none until it evaluates a policy."""
    if not present(repo, environment) or "what-if" not in repo.policies:
        return []
    return [
        scenario
        for scenario in repo.policies["what-if"]["scenarios"]
        if environment in scenario.get("environments", ENVIRONMENTS)
    ]


def request(scenario: dict, user: str, client: str) -> dict:
    """The What If question for one sign-in, by the user's object ID and the app's client ID."""
    conditions = {"clientAppType": scenario["client"]}
    if flow := scenario.get("flow"):
        conditions["authenticationFlow"] = {"transferMethod": flow}
    return {
        "signInIdentity": {"@odata.type": "#microsoft.graph.userSignIn", "userId": user},
        "signInContext": {
            "@odata.type": "#microsoft.graph.applicationContext",
            "includeApplications": [client],
        },
        "signInConditions": conditions,
        "appliedPoliciesOnly": True,
    }


def compare(
    scenario: dict, answer: list[dict], ids: dict[str, str], evaluated: set[str]
) -> tuple[str, str | None]:
    """A line for the report, and a problem unless exactly the expected policies apply. ids maps
    each policy's key to its object ID, as the policy stack recorded it."""
    keys = {item: key for key, item in ids.items()}
    applied = [result for result in answer if result.get("policyApplies")]
    mine = sorted(keys[r["id"]] for r in applied if r["id"] in keys)
    others = sorted(r.get("displayName", r["id"]) for r in applied if r["id"] not in keys)
    expected = sorted(set(scenario["expect"]) & evaluated)

    def named(found: list[str]) -> str:
        return ", ".join(KEY_PREFIX + key for key in found) or "no policy"

    line = f"What If: {scenario['name']}: {named(mine)}"
    if others:
        # Policies made outside this repository, such as Microsoft's own. Shown, not judged.
        line += f"; also {', '.join(others)}"
    if mine == expected:
        return line, None
    return line, f"What If: {scenario['name']}: expected {named(expected)}, found {named(mine)}"
