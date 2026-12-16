"""The service desk's accounts, which Entra keeps in step with its users over SCIM 2.0.

  POST   /scim/token       Entra's secret for a token that lasts an hour (scim_token.py)
  GET    /scim/Users       find accounts: ?filter=userName eq "..."
  POST   /scim/Users       create one           GET, PATCH, DELETE /scim/Users/<id>
  GET    /scim             whether a connection is set, and how many accounts there are. No names

Only users are provisioned. /Groups answers that there are none, because Entra's connection test
may ask, and it refuses to make one. An account keeps a few attributes and no others: creating one
leaves out what it does not know, and an update to an attribute it does not know is refused, so a
mapping nobody planned shows up as an error.

Entra disables an account when its person leaves the scope, and deletes it when the person is
deleted for good. A disabled account is still found, so coming back enables the same account.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import urllib.parse
import uuid
from datetime import UTC, datetime

from scim_store import Record, Table, Unavailable
from scim_token import Gate, Refused

USER = "urn:ietf:params:scim:schemas:core:2.0:User"
LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
SCIM, JSON = "application/scim+json", "application/json"
PARTITION = "account"
LONGEST = 1024  # Characters in one value.
PAGE = 100  # Accounts in one answer.
TRIES = 3  # Times an update is tried again, if another changed the account meanwhile.

# What an account holds, by each attribute's name in lower case: SCIM ignores case in names.
TEXT = {"username": "userName", "externalid": "externalId", "displayname": "displayName"}
NAME = {"givenname": "givenName", "familyname": "familyName", "formatted": "formatted"}
EMAIL = {"value", "type", "primary"}
SET_HERE = {"id", "meta", "schemas"}  # The app sets these. An update that names them is ignored.
EMAIL_PATH = re.compile(r'^emails\[type eq "([^"]{1,64})"\](?:\.(value|primary))?$', re.IGNORECASE)
# One comparison in a filter, such as userName eq "...", and what follows it.
TERM = re.compile(r'([^\s"]+(?:\[[^\]]*\][^\s"]*)?) eq ("(?:[^"\\]|\\.)*")(?: and |$)', re.I)

Answer = tuple[int, dict | None, str]


class Problem(Exception):
    """A request SCIM has an error for: the HTTP status, SCIM's word for it, and a sentence."""

    def __init__(self, status: int, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.kind = status, kind


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Endpoint:
    """gate and table are None until this tenant's connection and storage are set up."""

    def __init__(self, gate: Gate | None, table: Table | None) -> None:
        self.gate, self.table = gate, table

    def answer(
        self, method: str, address: str, base: str, authorization: str, body: bytes
    ) -> Answer:
        url = urllib.parse.urlsplit(address)
        path = url.path.rstrip("/")
        query = dict(urllib.parse.parse_qsl(url.query))
        try:
            if path == "/scim" and method == "GET":
                return 200, self.summary(), JSON
            if self.gate is None or self.table is None:
                return _error(404, "", "provisioning is not connected in this tenant")
            if path == "/scim/token" and method == "POST":
                return self.token(authorization, body)
            if not self.gate.opens(authorization):
                return _error(401, "", "a token from /scim/token is needed")
            return self.resource(method, path, query, f"{base}/scim", body)
        except Problem as problem:
            return _error(problem.status, problem.kind, str(problem))
        except Unavailable:
            # Entra tries again later. Saying an account does not exist would make a second one.
            return _error(503, "", "the account store is not available")

    def summary(self) -> dict:
        """For the pipeline's check, which has no credentials: counts only, never who."""
        told: dict = {"app": "service-desk accounts", "connected": self.gate is not None}
        if self.table is not None:
            active = [record.data["active"] for record in self.accounts()]
            told["accounts"] = {"active": active.count(True), "disabled": active.count(False)}
        return told

    def token(self, authorization: str, body: bytes) -> Answer:
        form = dict(urllib.parse.parse_qsl(body.decode("utf-8", "replace")))
        try:
            return 200, self.gate.exchange(authorization, form), JSON
        except Refused as reason:
            told = {"error": reason.code, "error_description": str(reason)}
            return reason.status, told, JSON

    def resource(self, method: str, path: str, query: dict, base: str, body: bytes) -> Answer:
        kind, _, identifier = path.removeprefix("/scim/").partition("/")
        if method == "GET" and not identifier:
            if kind == "Users":
                return 200, self.search(query, base), SCIM
            if kind == "Groups":
                return 200, _page([], query), SCIM
            if kind == "ServiceProviderConfig":
                return 200, CONFIG, SCIM
            if kind == "Schemas":
                return 200, _page([SCHEMA], query), SCIM
        if kind == "Groups" and method == "POST":
            return _error(501, "", "only users are provisioned")
        if kind != "Users" or "/" in identifier:
            return _error(404, "", "there is nothing at this address")
        if method == "POST" and not identifier:
            return 201, _shown(self.create(_document(body)), base), SCIM
        if identifier and method == "GET":
            return 200, _shown(self.find(identifier).data, base), SCIM
        if identifier and method == "PATCH":
            return 200, _shown(self.update(identifier, _document(body)), base), SCIM
        if identifier and method == "DELETE":
            self.table.delete(PARTITION, self.find(identifier).key)
            return 204, None, SCIM
        return _error(405, "", f"{method} is not used here")

    def accounts(self) -> list[Record]:
        """Every account, oldest first. A rename cut off half way leaves the account under both
        names, so the older copy is removed: otherwise its name could never be used again."""
        kept: dict[str, Record] = {}
        for record in self.table.all(PARTITION):
            other = kept.get(record.data["id"])
            if other is None:
                kept[record.data["id"]] = record
                continue
            old, new = sorted((other, record), key=lambda r: r.data["lastModified"])
            self.table.delete(PARTITION, old.key)
            kept[record.data["id"]] = new
        return sorted(kept.values(), key=lambda r: r.data["created"])

    def find(self, identifier: str) -> Record:
        for record in self.accounts():
            if record.data["id"] == identifier:
                return record
        raise Problem(404, "", "there is no such account")

    def search(self, query: dict, base: str) -> dict:
        terms = _terms(query["filter"]) if query.get("filter") else []
        found = [r.data for r in self.accounts() if all(_matches(r.data, *t) for t in terms)]
        return _page([_shown(account, base) for account in found], query)

    def create(self, sent: dict) -> dict:
        account: dict = {"active": True}
        for path, value in _leaves(sent):
            try:
                _set(account, "add", path, value)
            except Problem as problem:
                if problem.kind != "invalidPath":  # An attribute accounts do not have.
                    raise
        _require_name(account)
        account |= {"id": str(uuid.uuid4()), "created": now()}
        account["lastModified"] = account["created"]
        if not self.table.insert(PARTITION, _key(account), account):
            raise Problem(409, "uniqueness", "an account with this userName already exists")
        return account

    def update(self, identifier: str, sent: dict) -> dict:
        operations = {k.lower(): v for k, v in sent.items()}.get("operations")
        if not isinstance(operations, list) or not operations:
            raise Problem(400, "invalidSyntax", "a PATCH needs a list of Operations")
        for _ in range(TRIES):
            record = self.find(identifier)
            account = copy.deepcopy(record.data)
            for operation in operations:  # All of them, or none: only the result is saved.
                _apply(account, operation)
            _require_name(account)
            if account == record.data:
                return account
            account["lastModified"] = now()
            if self.save(record, account):
                return account
        raise Problem(409, "", "the account kept changing: try again")

    def save(self, record: Record, account: dict) -> bool:
        """False if another request changed the account since it was read."""
        key = _key(account)
        if key == record.key:
            return self.table.replace(PARTITION, record, account)
        # The key is the name, so the table itself refuses a name that is taken.
        if not self.table.insert(PARTITION, key, account):
            raise Problem(409, "uniqueness", "an account with this userName already exists")
        self.table.delete(PARTITION, record.key)
        return True


def _key(account: dict) -> str:
    """One account for each userName, whatever its case, as a key the table accepts."""
    return hashlib.sha256(account["userName"].casefold().encode()).hexdigest()


def _document(body: bytes) -> dict:
    try:
        sent = json.loads(body)
    except ValueError:
        sent = None
    if not isinstance(sent, dict):
        raise Problem(400, "invalidSyntax", "the request is not a JSON document")
    return sent


def _require_name(account: dict) -> None:
    if not account.get("userName"):
        raise Problem(400, "invalidValue", "an account needs a userName")


def _plain(path: str) -> str:
    """A path without the schema that Entra may write before it."""
    return path[len(USER) + 1 :] if path.lower().startswith(USER.lower() + ":") else path


def _leaves(sent: dict) -> list[tuple[str, object]]:
    """Each attribute that has a value, with a name's parts as paths of their own."""
    found = []
    for path, value in sent.items():
        if path.lower() == "name" and isinstance(value, dict):
            found += [(f"name.{part}", text) for part, text in value.items()]
        else:
            found.append((path, value))
    return [(path, value) for path, value in found if value is not None]


def _apply(account: dict, operation: object) -> None:
    sent = {k.lower(): v for k, v in operation.items()} if isinstance(operation, dict) else {}
    action = str(sent.get("op")).lower()  # Entra writes Add, Replace and Remove.
    if action not in ("add", "replace", "remove"):
        raise Problem(400, "invalidSyntax", "an operation is add, replace or remove")
    if path := sent.get("path"):
        return _set(account, action, str(path), sent.get("value"))
    if action == "remove":
        raise Problem(400, "noTarget", "a remove operation needs a path")
    if not isinstance(sent.get("value"), dict):
        raise Problem(400, "invalidValue", "an operation without a path needs attributes")
    for name, value in sent["value"].items():
        if name.lower() not in SET_HERE:
            _set(account, action, name, value)


def _set(account: dict, action: str, path: str, value: object) -> None:
    path = _plain(path)
    low = path.lower()
    first, _, rest = low.partition(".")
    gone = action == "remove" or value is None
    if low in TEXT:
        _put(account, TEXT[low], None if gone else _text(value))
    elif low == "active":
        if gone:
            raise Problem(400, "invalidValue", "active is true or false")
        account["active"] = _flag(value)
    elif first == "name" and rest in NAME:
        name = account.setdefault("name", {})
        _put(name, NAME[rest], None if gone else _text(value))
    elif low == "name" and gone:
        account.pop("name", None)
    elif low == "name" and isinstance(value, dict):
        for part, text in value.items():
            _set(account, action, f"name.{part}", text)
    elif low == "emails":
        account["emails"] = [] if gone else _emails(value)
    elif match := EMAIL_PATH.match(path):
        _set_email(account, match.group(1), (match.group(2) or "value").lower(), gone, value)
    else:
        raise Problem(400, "invalidPath", f"accounts have no attribute {path[:100]}")


def _put(target: dict, name: str, value: str | None) -> None:
    if value is None:
        target.pop(name, None)
    else:
        target[name] = value


def _set_email(account: dict, kind: str, part: str, gone: bool, value: object) -> None:
    emails = account.setdefault("emails", [])
    mine = next((e for e in emails if e.get("type", "").lower() == kind.lower()), None)
    if gone:
        account["emails"] = [e for e in emails if e is not mine]
        return
    if mine is None:
        emails.append(mine := {"type": kind})
    mine[part] = _flag(value) if part == "primary" else _text(value)


def _emails(value: object) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(e, dict) for e in value):
        raise Problem(400, "invalidValue", "emails is a list")
    return [
        {k: _flag(v) if k == "primary" else _text(v) for k, v in e.items() if k in EMAIL}
        for e in value
    ]


def _text(value: object) -> str:
    if not isinstance(value, str) or len(value) > LONGEST:
        raise Problem(400, "invalidValue", f"a value must be text of at most {LONGEST} characters")
    return value


def _flag(value: object) -> bool:
    """Entra may send true and false as the words "True" and "False"."""
    found = {"true": True, "false": False}.get(str(value).lower())
    if found is None:
        raise Problem(400, "invalidValue", "the value is true or false")
    return found


def _terms(text: str) -> list[tuple[str, str]]:
    """The attribute and value of each comparison. Entra uses only "eq", joined by "and"."""
    terms, at, text = [], 0, text.strip()
    try:
        while not terms or at < len(text):
            match = TERM.match(text, at)
            terms.append((match.group(1), json.loads(match.group(2))))
            at = match.end()
    except (AttributeError, ValueError):  # No match, or text that is not properly quoted.
        raise Problem(400, "invalidFilter", 'a filter compares attributes with eq "..."') from None
    return terms


def _matches(account: dict, path: str, value: str) -> bool:
    path = _plain(path)
    low = path.lower()
    if low == "username":
        return account["userName"].casefold() == value.casefold()
    if low in ("id", "externalid"):
        return account.get("id" if low == "id" else "externalId") == value
    if (match := EMAIL_PATH.match(path)) and (match.group(2) or "value").lower() == "value":
        return any(
            e.get("type", "").lower() == match.group(1).lower()
            and e.get("value", "").casefold() == value.casefold()
            for e in account.get("emails", [])
        )
    raise Problem(400, "invalidFilter", f"accounts cannot be found by {path[:100]}")


def _page(found: list[dict], query: dict) -> dict:
    try:
        start = max(int(query.get("startIndex", 1)), 1)
        count = min(max(int(query.get("count", PAGE)), 0), PAGE)
    except ValueError:
        raise Problem(400, "invalidValue", "startIndex and count are numbers") from None
    shown = found[start - 1 : start - 1 + count]
    return {
        "schemas": [LIST],
        "totalResults": len(found),
        "startIndex": start,
        "itemsPerPage": len(shown),
        "Resources": shown,
    }


def _shown(account: dict, base: str) -> dict:
    kept = {k: v for k, v in account.items() if k not in ("created", "lastModified")}
    meta = {
        "resourceType": "User",
        "created": account["created"],
        "lastModified": account["lastModified"],
        "location": f"{base}/Users/{account['id']}",
    }
    return {"schemas": [USER], **kept, "meta": meta}


def _error(status: int, kind: str, detail: str) -> Answer:
    told = {"schemas": [ERROR], "status": str(status), "detail": detail}
    return status, {**told, "scimType": kind} if kind else told, SCIM


CONFIG = {
    "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
    "patch": {"supported": True},
    "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
    "filter": {"supported": True, "maxResults": PAGE},
    "changePassword": {"supported": False},
    "sort": {"supported": False},
    "etag": {"supported": False},
    "authenticationSchemes": [
        {"type": "oauthbearertoken", "name": "OAuth bearer token", "description": "/scim/token"}
    ],
}


def _attribute(name: str, kind: str = "string", parts: tuple = (), **more) -> dict:
    told = {"name": name, "type": kind, "multiValued": False, "required": False, **more}
    return told | ({"subAttributes": [_attribute(*part) for part in parts]} if parts else {})


SCHEMA = {
    "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"],
    "id": USER,
    "name": "User",
    "attributes": [
        _attribute("userName", required=True, caseExact=False, uniqueness="server"),
        _attribute("externalId", caseExact=True),
        _attribute("displayName"),
        _attribute("active", "boolean"),
        _attribute("name", "complex", tuple((part,) for part in NAME.values())),
        _attribute(
            "emails",
            "complex",
            (("value",), ("type",), ("primary", "boolean")),
            multiValued=True,
        ),
    ],
}
