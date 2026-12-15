"""Who may call the SCIM endpoint: Entra's provisioning service in this tenant, and nobody else.

No secret is stored on either side. The provisioning service sends a short-lived token that Entra
signed, naming this tenant's workload identity. If every claim is exactly the one configured, it
gets a token of this app's own: random, good for an hour, and only for the SCIM endpoint. The table
keeps its hash, so it survives a restart and reading the table gives nobody a token that works.

Each token is tied to the connection it was issued for. Changing or removing the connection's
settings therefore cuts off every token at once, whatever time it has left.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

import jwt
from scim_store import Table

GRANT = "client_credentials"
ASSERTION = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ALGORITHM = "RS256"  # What Entra signs with. Naming it refuses unsigned and shared-key tokens.
LEEWAY = 120  # Seconds that Entra's clock and this one may differ.
TOKEN_TIME = 60 * 60
KEYS_AGAIN = 60  # Seconds before an unknown signing key makes the app ask Microsoft again.
KEYS_OLD = 24 * 60 * 60
BEARER = re.compile(r"^Bearer ([A-Za-z0-9_-]{43})$", re.IGNORECASE)
PARTITION = "token"


class Refused(Exception):
    """Why a token request was refused, as an OAuth error code and a sentence."""

    def __init__(self, status: int, code: str, reason: str) -> None:
        super().__init__(reason)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Connection:
    """What Entra must present. An administrator records these when provisioning is connected."""

    tenant: str
    client: str  # The client identifier the provisioning settings name
    audience: str  # This tenant's workload identity, exactly as Entra writes it
    caller: str  # The provisioning service's own application ID

    @property
    def complete(self) -> bool:
        return all((self.tenant, self.client, self.audience, self.caller))

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant}/v2.0"

    @property
    def keys_at(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant}/discovery/v2.0/keys"

    @property
    def mark(self) -> str:
        """Identifies this exact connection, so that a token works for no other."""
        told = "\n".join((self.tenant, self.client, self.audience, self.caller))
        return hashlib.sha256(told.encode()).hexdigest()


class Keys:
    """This tenant's signing keys, from Microsoft's address for them and nowhere else."""

    def __init__(self, fetch: Callable[[], dict], now: Callable[[], float] = time.time) -> None:
        self._fetch, self._now = fetch, now
        self._keys: dict[str, jwt.PyJWK] = {}
        self._asked = float("-inf")

    def find(self, key_id: str) -> jwt.PyJWK | None:
        """Keys change without notice, so an unknown one is looked up again. It is not looked up
        for every request, or anyone could make this app call Microsoft without end."""
        age = self._now() - self._asked
        if age > KEYS_OLD or (key_id not in self._keys and age > KEYS_AGAIN):
            self._asked = self._now()
            try:
                found = jwt.PyJWKSet.from_dict(self._fetch()).keys
                self._keys = {key.key_id: key for key in found if key.key_id}
            except (OSError, ValueError, jwt.PyJWTError):
                pass  # The keys already held still work. An unknown one stays unknown.
        return self._keys.get(key_id)


class Gate:
    def __init__(
        self, connection: Connection, keys: Keys, table: Table, now: Callable[[], float] = time.time
    ) -> None:
        self.connection, self.keys, self.table, self.now = connection, keys, table, now

    def exchange(self, form: dict[str, str]) -> dict:
        """A token of this app's own for one that Entra signed, or Refused."""
        if form.get("grant_type") != GRANT:
            raise Refused(400, "unsupported_grant_type", f"the grant type must be {GRANT}")
        if form.get("client_assertion_type") != ASSERTION or not form.get("client_assertion"):
            raise Refused(400, "invalid_request", "a signed JWT assertion is needed")
        if form.get("client_id") != self.connection.client:
            raise Refused(401, "invalid_client", "the client identifier is not the one configured")
        self._check(form["client_assertion"])
        now = self.now()
        for record in self.table.all(PARTITION):
            if record.data["expires"] <= now:
                self.table.delete(PARTITION, record.key)
        token = secrets.token_urlsafe(32)
        data = {"expires": int(now + TOKEN_TIME), "for": self.connection.mark}
        self.table.insert(PARTITION, _hash(token), data)
        return {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_TIME}

    def opens(self, header: str) -> bool:
        """Whether this Authorization header carries a live token issued for this connection."""
        sent = BEARER.match(header)
        record = self.table.get(PARTITION, _hash(sent.group(1))) if sent else None
        return (
            record is not None
            and record.data["expires"] > self.now()
            and record.data["for"] == self.connection.mark
        )

    def _check(self, assertion: str) -> None:
        wanted = self.connection
        try:
            key = self.keys.find(str(jwt.get_unverified_header(assertion).get("kid")))
            if key is None:
                raise Refused(401, "invalid_client", "the assertion's signing key is not Entra's")
            claims = jwt.decode(
                assertion,
                key,
                algorithms=[ALGORITHM],
                issuer=wanted.issuer,
                leeway=LEEWAY,
                options={
                    "require": ["iss", "aud", "azp", "iat", "nbf", "exp"],
                    "verify_aud": False,  # Compared below, where a list is not accepted either.
                },
            )
        except jwt.ExpiredSignatureError:
            raise Refused(401, "invalid_client", "the assertion has expired") from None
        except jwt.InvalidIssuerError:
            raise Refused(401, "invalid_client", "another tenant issued the assertion") from None
        except jwt.PyJWTError as error:
            reason = f"the assertion is not valid ({type(error).__name__})"
            raise Refused(401, "invalid_client", reason) from None
        # Entra signed it, in this tenant. These two are application IDs, not secrets, and whoever
        # connects provisioning needs to see which ones Entra really sends.
        if claims["aud"] != wanted.audience:
            reason = f"the assertion is for another audience: {str(claims['aud'])[:100]}"
            raise Refused(401, "invalid_client", reason)
        if claims["azp"] != wanted.caller:
            reason = f"another application asked for the assertion: {str(claims['azp'])[:100]}"
            raise Refused(401, "invalid_client", reason)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
