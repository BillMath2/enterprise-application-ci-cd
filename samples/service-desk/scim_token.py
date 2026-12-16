"""Who may call the SCIM endpoint: Entra's provisioning service in this tenant, and nobody else.

Entra signs in with the OAuth2 client credentials grant. It presents a client identifier and a
secret, and gets a token of this app's own: random, good for an hour, and only for the SCIM
endpoint. The secret itself opens nothing else.

`entra-iac bootstrap <env> provisioning` makes the secret and gives it to Entra. This app holds
only its hash, so neither its settings nor its table give anyone a credential that works. The
secret is 256 random bits, which nobody can guess from a hash, so a plain one is enough.

Each token is tied to the connection it was issued for. Changing or removing the connection's
settings therefore cuts off every token at once, whatever time it has left.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from scim_store import Table

GRANT = "client_credentials"
TOKEN_TIME = 60 * 60
HASH = re.compile(r"^[0-9a-f]{64}$")
BEARER = re.compile(r"^Bearer ([A-Za-z0-9_-]{43})$", re.IGNORECASE)
PARTITION = "token"


class Refused(Exception):
    """Why a token request was refused, as an OAuth error code and a sentence."""

    def __init__(self, status: int, code: str, reason: str) -> None:
        super().__init__(reason)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Connection:
    """What Entra must present. The setup script records these when it connects provisioning."""

    client: str
    secret_hash: str  # SHA-256, in lower-case hexadecimal

    @property
    def complete(self) -> bool:
        return bool(self.client and HASH.match(self.secret_hash))

    @property
    def mark(self) -> str:
        """Identifies this exact connection, so that a token works for no other."""
        return _hash(f"{self.client}\n{self.secret_hash}")


class Gate:
    def __init__(
        self, connection: Connection, table: Table, now: Callable[[], float] = time.time
    ) -> None:
        self.connection, self.table, self.now = connection, table, now

    def exchange(self, authorization: str, form: dict[str, str]) -> dict:
        """A token for the right client identifier and secret, or Refused."""
        if form.get("grant_type") != GRANT:
            raise Refused(400, "unsupported_grant_type", f"the grant type must be {GRANT}")
        client, secret = _presented(authorization, form)
        right = hmac.compare_digest(_hash(secret), self.connection.secret_hash)
        if client != self.connection.client or not right:
            reason = "the client identifier or secret is not the one configured"
            raise Refused(401, "invalid_client", reason)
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


def _presented(authorization: str, form: dict[str, str]) -> tuple[str, str]:
    """The client identifier and secret: from the Authorization header, where Entra puts them
    unless it is told otherwise, or else from the form."""
    kind, _, text = authorization.partition(" ")
    if kind.lower() != "basic":
        return form.get("client_id", ""), form.get("client_secret", "")
    try:
        client, _, secret = base64.b64decode(text, validate=True).decode().partition(":")
    except ValueError:  # Not base64, or not text.
        return "", ""
    return urllib.parse.unquote_plus(client), urllib.parse.unquote_plus(secret)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
