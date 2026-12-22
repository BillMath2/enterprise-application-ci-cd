"""SAML sign-in: which signing certificate is active, and what a SAML application may hold.

Terraform makes each signing certificate an application's file lists. Which one Entra signs with
is a property Terraform does not set, so the deploy job sets it once the certificates exist, to
the one the file marks active. A certificate comes with three credentials on the enterprise
application, a signing key, a verifying key, and a password for the signing key, all named after
it and all identified by its thumbprint. Verify accepts those, and nothing else.

Logs are public, so messages name keys and certificate names, never a certificate.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date

from entra_iac.repository import Repository

# Days before a certificate expires when verify starts to warn, and how often it warns again.
WARN_DAYS = (60, 30, 7)


def wanted(repo: Repository) -> dict[str, dict]:
    """Each SAML application's certificates, by name, and which one is active. A retiring one,
    from Phase 9, keeps them until it is retired."""
    found = {}
    for key, app in sorted(repo.applications.items()):
        if app["lifecycle"] == "retired" or (app.get("signOn") or {}).get("mode") != "saml":
            continue
        certificates = app.get("signingCertificates", [])
        found[key] = {
            "active": next((c["name"] for c in certificates if c["active"]), None),
            "expires": {c["name"]: date.fromisoformat(c["expires"]) for c in certificates},
        }
    return found


def pending(
    wanted_now: dict[str, dict], outputs: dict[str, dict], current: dict[str, str | None]
) -> list[dict]:
    """The SAML applications whose active certificate is not the one their file marks.

    "outputs" is what Terraform last recorded for each application, including its certificates'
    thumbprints. A certificate that does not exist yet is named, not identified: it is made in
    this release, and the deploy job finds its thumbprint after Terraform has run.
    """
    changes = []
    for key, settings in sorted(wanted_now.items()):
        made = (outputs.get(key) or {}).get("signing_certificates") or {}
        thumbprint = made.get(settings["active"])
        if thumbprint is None or (current.get(key) or "").upper() != thumbprint.upper():
            changes.append({"key": key, "activate": settings["active"]})
    return changes


def summary(change: dict) -> str:
    return f"activate {change['key']}: signing certificate {change['activate']}"


def identifier(credential: dict) -> str:
    """A credential's identifier as hex. A signing certificate's credentials use its thumbprint."""
    try:
        return base64.b64decode(credential.get("customKeyIdentifier") or "").hex().upper()
    except (binascii.Error, ValueError):
        return ""


def credential_problems(enterprise: dict, certificates: dict[str, str]) -> list[str]:
    """What is wrong with a SAML application's credentials. "certificates" is each certificate
    its file lists, by name, with its thumbprint.

    Each certificate must have exactly its three credentials: a signing key, a verifying key,
    and the signing key's password, which has the signing key's ID. Without the signing key or
    its password, Entra cannot sign with the certificate. Any other credential is refused.
    """
    wanted_ids = {t.upper() for t in certificates.values()}
    keys = enterprise.get("keyCredentials") or []
    passwords = enterprise.get("passwordCredentials") or []
    problems = []
    others = [c for c in keys + passwords if identifier(c) not in wanted_ids]
    if others:
        problems.append(
            f"its enterprise application has {len(others)} credential(s) its file does not list"
        )
    for name, thumbprint in sorted(certificates.items()):
        mine = [c for c in keys if identifier(c) == thumbprint.upper()]
        signing = [c for c in mine if c.get("usage") == "Sign"]
        verifying = [c for c in mine if c.get("usage") == "Verify"]
        password = [c for c in passwords if identifier(c) == thumbprint.upper()]
        whole = len(mine) == 2 and len(signing) == len(verifying) == len(password) == 1
        if not whole or signing[0].get("keyId") != password[0].get("keyId"):
            problems.append(
                f"signing certificate {name} does not have exactly its signing key, "
                "verifying key, and the signing key's password"
            )
    return problems


def expiry(settings: dict, today: date) -> tuple[list[str], list[str]]:
    """Warnings for certificates that expire soon, and a problem if the active one has.

    A certificate ends at midnight UTC at the start of the date its file gives, so on that date
    it has already expired.
    """
    warnings, problems = [], []
    for name, expires in sorted(settings["expires"].items()):
        left = (expires - today).days
        if left <= 0 and name == settings["active"]:
            problems.append(f"its active signing certificate {name} expired on {expires}")
        elif left <= 0:
            warnings.append(f"signing certificate {name} expired on {expires}; remove it")
        elif left <= max(WARN_DAYS):
            limit = min(d for d in WARN_DAYS if left <= d)
            warnings.append(
                f"signing certificate {name} expires in {left} days, within {limit}: "
                "see docs/runbooks/rotate-a-saml-certificate.md"
            )
    return warnings, problems
