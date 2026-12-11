"""Confirm that each domain belongs to the tenant ID recorded for it.

Microsoft publishes a tenant's ID without a sign-in, so this needs no credentials.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from entra_iac.repository import Problem, Repository

URL = "https://login.microsoftonline.com/{domain}/v2.0/.well-known/openid-configuration"
ISSUER = re.compile(r"^https://login\.microsoftonline\.com/([0-9a-f-]{36})/v2\.0$")


class LookupFailed(Exception):
    """The answer is unknown. This is not the same as a mismatch."""


def lookup(domain: str, attempts: int = 3) -> str | None:
    """Return the tenant ID for a domain, or None if no tenant holds it."""
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(URL.format(domain=domain), timeout=20) as response:
                match = ISSUER.match(json.load(response)["issuer"])
                if match is None:
                    raise LookupFailed("Microsoft returned an unexpected issuer")
                return match.group(1)
        except urllib.error.HTTPError as error:
            if error.code == 400:
                return None
            reason = f"HTTP {error.code}"
        except (OSError, ValueError, KeyError) as error:
            reason = str(error)
        if attempt < attempts:
            time.sleep(2**attempt)
    raise LookupFailed(reason)


def check_tenants(repo: Repository, find: Callable[[str], str | None] = lookup) -> list[Problem]:
    problems = []
    for name, env in repo.environments.items():
        path = f"environments/{name}.json"
        for field in ("customDomain", "initialDomain"):
            if not (domain := env.get(field)):
                continue
            try:
                actual = find(domain)
            except LookupFailed as error:
                problems.append(Problem(path, f"could not check {domain}: {error}"))
                continue
            if actual is None:
                problems.append(Problem(path, f"no tenant holds {domain}"))
            elif actual != env["tenantId"]:
                problems.append(
                    Problem(path, f"{domain} belongs to {actual}, not {env['tenantId']}")
                )
    return problems
