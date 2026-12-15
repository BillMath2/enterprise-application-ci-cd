"""Where the SCIM endpoint keeps its records: one Azure Table, reached as the managed identity.

The app scales to zero, and what it holds in memory goes with it, so accounts and tokens are kept
here. No key is stored or used: the storage account refuses keys, and the identity may read and
write this one table and nothing else. Each record is a JSON document under a partition and a key.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

RESOURCE = "https://storage.azure.com/"
VERSION = "2020-12-06"  # A storage API version whose tables take Entra's tokens.
MISSING, TAKEN, CHANGED = 404, 409, 412


class Unavailable(Exception):
    """The table could not be read or written. Nothing is assumed about what it holds."""


@dataclass(frozen=True)
class Record:
    key: str
    etag: str  # Changes with every write, so a write based on an old copy is refused.
    data: dict


class Table:
    def __init__(self, url: str, token: Callable[[], tuple[str, float]]) -> None:
        """token() returns an access token for storage, and when it expires."""
        self.url, self._new_token = url.rstrip("/"), token
        self._token, self._until = "", 0.0

    def all(self, partition: str) -> list[Record]:
        found, more = [], {}
        while True:
            query = urllib.parse.urlencode(
                {"$filter": f"PartitionKey eq '{partition}'", **more}, quote_via=urllib.parse.quote
            )
            _, headers, body = self._send("GET", f"()?{query}")
            found += [_record(row) for row in body.get("value", [])]
            # A long answer comes in parts, and each part says where the next one starts.
            more = {
                name: headers[f"x-ms-continuation-{name.lower()}"]
                for name in ("NextPartitionKey", "NextRowKey")
                if headers.get(f"x-ms-continuation-{name.lower()}")
            }
            if not more:
                return found

    def get(self, partition: str, key: str) -> Record | None:
        status, _, body = self._send("GET", _entity(partition, key), accept=(MISSING,))
        return None if status == MISSING else _record(body)

    def insert(self, partition: str, key: str, data: dict) -> bool:
        """False if the key is taken. The table decides, so two callers cannot both succeed."""
        status, _, _ = self._send("POST", "", _row(partition, key, data), accept=(TAKEN,))
        return status != TAKEN

    def replace(self, partition: str, record: Record, data: dict) -> bool:
        """False if the record has changed, or gone, since it was read."""
        status, _, _ = self._send(
            "PUT",
            _entity(partition, record.key),
            _row(partition, record.key, data),
            etag=record.etag,
            accept=(MISSING, CHANGED),
        )
        return status not in (MISSING, CHANGED)

    def delete(self, partition: str, key: str) -> None:
        self._send("DELETE", _entity(partition, key), etag="*", accept=(MISSING,))

    def _send(
        self,
        method: str,
        path: str,
        row: dict | None = None,
        etag: str | None = None,
        accept: tuple[int, ...] = (),
    ) -> tuple[int, dict, dict]:
        headers = {
            "Authorization": f"Bearer {self._bearer()}",
            "x-ms-version": VERSION,
            "x-ms-date": time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime()),
            "Accept": "application/json;odata=fullmetadata",  # The form that gives each etag.
            "Prefer": "return-no-content",
        }
        if row is not None:
            headers["Content-Type"] = "application/json"
        if etag is not None:
            headers["If-Match"] = etag
        data = None if row is None else json.dumps(row).encode()
        request = urllib.request.Request(self.url + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                status, answer, body = response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            status, answer, body = error.code, error.headers, b""
            if status not in accept:
                raise Unavailable(f"storage answered HTTP {status} to a {method}") from None
        except OSError:
            raise Unavailable(f"storage did not answer a {method}") from None
        return status, {k.lower(): v for k, v in answer.items()}, json.loads(body or b"{}")

    def _bearer(self) -> str:
        if time.time() > self._until - 300:  # Renewed five minutes early.
            try:
                self._token, self._until = self._new_token()
            except (OSError, RuntimeError, KeyError, ValueError):
                raise Unavailable("the managed identity gave no token for storage") from None
        return self._token


def _entity(partition: str, key: str) -> str:
    return f"(PartitionKey='{partition}',RowKey='{key}')"


def _row(partition: str, key: str, data: dict) -> dict:
    return {"PartitionKey": partition, "RowKey": key, "Data": json.dumps(data)}


def _record(row: dict) -> Record:
    return Record(row["RowKey"], row["odata.etag"], json.loads(row["Data"]))
