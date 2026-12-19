"""Provisioning into the sample app: the real app on a local port, with Entra's requests.

The table is a stand-in that follows Azure Table Storage's rules. Most requests are copied from
Microsoft's SCIM documentation.
"""

import base64
import hashlib
import http.client
import importlib.util
import json
import re
import sys
import threading
import time
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SAMPLE = Path(__file__).parents[2] / "samples" / "service-desk"
TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
CLIENT, MADE_UP, OTHER = "service-desk-scim", "s" * 43, "o" * 43  # The right secret, and not it.
USER = "urn:ietf:params:scim:schemas:core:2.0:User"
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
PATCH = ["urn:ietf:params:scim:api:messages:2.0:PatchOp"]


class Storage(BaseHTTPRequestHandler):
    """One table, and the address a managed identity gets its tokens from."""

    def setup(self):
        super().setup()
        self.table = self.server.table

    def log_message(self, *args):
        pass

    def answer(self, status, body=None, **headers):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def serve(self):
        table, url = self.table, urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/identity":
            assert query["resource"] == "https://storage.azure.com/"
            assert query["client_id"] == "mi-client"
            return self.answer(200, {"access_token": "mi", "expires_on": str(time.time() + 3600)})
        assert self.headers["Authorization"] == "Bearer mi"
        assert self.headers["x-ms-version"] >= "2020-12-06" and self.headers["x-ms-date"]
        length = int(self.headers.get("Content-Length") or 0)
        sent = json.loads(self.rfile.read(length) or b"{}")
        if table.down:
            return self.answer(500)
        with table.lock:
            found = re.fullmatch(r"/scim\(PartitionKey='(\w+)',RowKey='(\w+)'\)", url.path)
            if found:
                return self.one(found.groups(), sent)
            if self.command == "POST":
                key = (sent["PartitionKey"], sent["RowKey"])
                if key in table.rows:
                    return self.answer(409)
                table.write(key, sent["Data"])
                return self.answer(204)
            assert url.path == "/scim()"
            partition = re.fullmatch(r"PartitionKey eq '(\w+)'", query["$filter"]).group(1)
            keys = sorted(k for k in table.rows if k[0] == partition)
            start = next((i for i, k in enumerate(keys) if k[1] >= query.get("NextRowKey", "")), 0)
            more = {}
            if len(keys) > start + table.page:
                more = {"x-ms-continuation-NextPartitionKey": partition}
                more["x-ms-continuation-NextRowKey"] = keys[start + table.page][1]
            rows = [table.row(k) for k in keys[start : start + table.page]]
            self.answer(200, {"value": rows}, **more)

    def one(self, key, sent):
        table = self.table
        if key not in table.rows:
            return self.answer(404)
        if self.command == "GET":
            return self.answer(200, table.row(key))
        if self.headers["If-Match"] not in ("*", table.rows[key][0]):
            return self.answer(412)
        if self.command == "DELETE":
            del table.rows[key]
        else:
            table.write(key, sent["Data"])
        self.answer(204)

    do_GET = do_POST = do_PUT = do_DELETE = serve


class Table:
    def __init__(self):
        self.rows, self.count, self.lock = {}, 0, threading.RLock()
        self.down, self.page = False, 1000

    def write(self, key, data):
        self.count += 1
        self.rows[key] = (f'W/"{self.count}"', data)

    def row(self, key):
        etag, data = self.rows[key]
        return {"odata.etag": etag, "PartitionKey": key[0], "RowKey": key[1], "Data": data}

    def held(self, partition):
        return [json.loads(data) for (p, _), (_, data) in self.rows.items() if p == partition]


def serve(handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    return httpd


@pytest.fixture
def table():
    found, httpd = Table(), serve(Storage)
    httpd.table = found
    found.address = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield found
    httpd.shutdown()


def hashed(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


@pytest.fixture
def start(table, monkeypatch):
    """Starts the app, as Azure does. Calling it again is a restart: only the table remains."""
    running = []
    monkeypatch.setitem(sys.modules, "msal", types.SimpleNamespace())
    monkeypatch.syspath_prepend(str(SAMPLE))
    settings = {
        "IDAC_TENANT_ID": TENANT,
        "IDAC_IDENTITY_CLIENT_ID": "mi-client",
        "IDENTITY_ENDPOINT": f"{table.address}/identity",
        "IDENTITY_HEADER": "header",
        "IDAC_SCIM_TABLE": f"{table.address}/scim",
        "IDAC_SCIM_CLIENT": CLIENT,
        "IDAC_SCIM_SECRET_HASH": hashed(MADE_UP),
    }

    def run(**changed):
        for name, value in {**settings, **changed}.items():
            monkeypatch.setenv(name, value)
        spec = importlib.util.spec_from_file_location("sample_scim_app", SAMPLE / "app.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        running.append(serve(module.Handler))
        return Client(module, running[-1].server_address[1])

    yield run
    for httpd in running:
        httpd.shutdown()


class Client:
    """Entra's provisioning service, as far as the app can tell."""

    def __init__(self, module, port):
        self.module, self.port, self.token = module, port, ""

    def send(self, method, path, body=None, token=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/scim+json"}
        if token := self.token if token is None else token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        connection.request(method, path, data, headers)
        response = connection.getresponse()
        found = response.read()
        self.kind = response.getheader("Content-Type")
        return response.status, json.loads(found) if found else None

    def ask(self, authorization=None, **form):
        """Entra sends its secret in the header, unless the test says otherwise."""
        form = urllib.parse.urlencode({"grant_type": "client_credentials", **form})
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        headers["Authorization"] = basic() if authorization is None else authorization
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", "/scim/token", form, headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def sign_in(self):
        status, told = self.ask()
        assert status == 200, told
        self.token = told["access_token"]
        return self

    def find(self, text):
        status, told = self.send("GET", f"/scim/Users?filter={urllib.parse.quote(text)}")
        assert status == 200, told
        return told["Resources"]

    def patch(self, user, *operations):
        body = {"schemas": PATCH, "Operations": list(operations)}
        return self.send("PATCH", f"/scim/Users/{user['id']}", body)


def basic(client=CLIENT, secret=MADE_UP):
    return "Basic " + base64.b64encode(f"{client}:{secret}".encode()).decode()


@pytest.fixture
def entra(start):
    return start().sign_in()


def person(name="test1@example.test", **more):
    """A new user, as Microsoft documents the request."""
    return {
        "schemas": [USER, ENTERPRISE],
        "externalId": "0a21f0f2-8d2a-4f8e-bf98-7363c4aed4ef",
        "userName": name,
        "active": True,
        "emails": [{"primary": True, "type": "work", "value": name}],
        "meta": {"resourceType": "User"},
        "name": {"formatted": "Given Family", "familyName": "Family", "givenName": "Given"},
        "roles": [],
        **more,
    }


def make(entra, name="test1@example.test", **more):
    status, user = entra.send("POST", "/scim/Users", person(name, **more))
    assert status == 201, user
    return user


# Who may call it.


def test_the_secret_gets_a_token_that_opens_the_accounts_and_nothing_else(entra, table):
    assert entra.send("GET", "/scim/Users")[0] == 200
    assert entra.kind == "application/scim+json"
    # The table holds its hash, so reading the table gives nobody a credential that works.
    held = json.dumps([str(row) for row in table.rows.items()])
    assert entra.token not in held and MADE_UP not in held and hashed(MADE_UP) not in held
    for page in ("/me", "/admin", "/saml/me"):
        assert entra.send("GET", page)[0] == 302  # Still asks for sign-in.


@pytest.mark.parametrize(
    "authorization",
    [
        pytest.param(basic(secret=OTHER), id="another secret"),
        pytest.param(basic(secret=""), id="no secret"),
        pytest.param(basic(secret=hashed(MADE_UP)), id="the hash the app holds"),
        pytest.param(basic(client="someone"), id="another client"),
        pytest.param(basic(client=""), id="no client"),
        pytest.param("Basic " + MADE_UP + "!", id="not base64"),
        pytest.param("Basic " + base64.b64encode(b"\xff\xfe").decode(), id="not text"),
        pytest.param("Basic", id="nothing after Basic"),
        pytest.param(f"Bearer {MADE_UP}", id="the secret as a token"),
        pytest.param("", id="nothing"),
    ],
)
def test_any_other_credential_gets_no_token(start, table, authorization):
    status, told = start().ask(authorization)
    assert (status, told["error"]) == (401, "invalid_client")
    assert table.held("token") == []


def test_the_header_is_used_before_the_form(start):
    """A request that carries both is judged by one of them, never by whichever is right."""
    status, _ = start().ask(basic(secret=OTHER), client_id=CLIENT, client_secret=MADE_UP)
    assert status == 401


@pytest.mark.parametrize("grant", ["password", "refresh_token", ""])
def test_any_other_kind_of_token_request_is_refused(start, grant):
    status, told = start().ask(grant_type=grant)
    assert (status, told["error"]) == (400, "unsupported_grant_type")


@pytest.mark.parametrize("token", ["", "x", "A" * 43, "é", MADE_UP])
def test_nothing_opens_without_a_token_the_app_issued(entra, token):
    user = make(entra)
    for method, path in (
        ("GET", "/scim/Users"),
        ("POST", "/scim/Users"),
        ("GET", "/scim/Groups"),
        ("PATCH", f"/scim/Users/{user['id']}"),
        ("DELETE", f"/scim/Users/{user['id']}"),
    ):
        status, told = entra.send(method, path, person(), token=urllib.parse.quote(token))
        assert (status, told["status"]) == (401, "401")
    assert len(entra.find('userName eq "test1@example.test"')) == 1


def test_the_secret_may_also_come_in_the_form(start):
    status, told = start().ask("", client_id=CLIENT, client_secret=MADE_UP)
    assert (status, told["token_type"], told["expires_in"]) == (200, "Bearer", 3600)


def test_a_token_lasts_an_hour_and_is_then_forgotten(start, table):
    entra = start()
    gate = entra.module.ACCOUNTS.gate
    # A fixed clock, part way through a second, so that the expiry the app records is cut to
    # a whole second below an hour later. Reading the real clock made the test depend on timing.
    gate.now = lambda: 1_000_000.75
    entra.sign_in()
    [record] = table.held("token")
    assert record["expires"] == 1_003_600
    gate.now = lambda: record["expires"] - 1
    assert entra.send("GET", "/scim/Users")[0] == 200
    gate.now = lambda: record["expires"]
    assert entra.send("GET", "/scim/Users")[0] == 401
    entra.ask()
    assert len(table.held("token")) == 1


def test_a_new_secret_cuts_off_the_old_one_and_its_tokens_at_once(entra, start):
    changed = start(IDAC_SCIM_SECRET_HASH=hashed(OTHER))
    assert changed.send("GET", "/scim/Users", token=entra.token)[0] == 401
    assert changed.ask()[0] == 401
    assert changed.ask(basic(secret=OTHER))[0] == 200


@pytest.mark.parametrize(
    "changed",
    [
        {"IDAC_SCIM_CLIENT": ""},
        {"IDAC_SCIM_SECRET_HASH": ""},
        {"IDAC_SCIM_SECRET_HASH": MADE_UP},  # The secret itself, where its hash belongs.
    ],
)
def test_the_endpoint_is_closed_without_a_whole_connection(entra, start, changed):
    off = start(**changed)
    assert off.send("GET", "/scim")[1]["connected"] is False
    assert off.send("GET", "/scim/Users", token=entra.token)[0] == 404
    assert off.ask()[0] == 404
    # Put back as it was, a token with time left works again.
    assert start().send("GET", "/scim/Users", token=entra.token)[0] == 200


# What Entra does with it.


def test_the_connection_test_finds_nobody(entra):
    assert entra.find('userName eq "4a1a5ad3-5a8f-4f5c-8bb7-0f0b6a7ee0c1"') == []
    status, told = entra.send("GET", '/scim/Groups?filter=displayName%20eq%20"x"')
    assert (status, told["totalResults"]) == (200, 0)


def test_a_new_user_is_kept_as_sent_and_found_again(entra):
    user = make(entra)
    assert user["schemas"] == [USER] and user["meta"]["resourceType"] == "User"
    assert user["meta"]["location"].endswith(f"/scim/Users/{user['id']}")
    sent = person()
    for name in ("externalId", "userName", "active", "emails", "name"):
        assert user[name] == sent[name]
    assert "roles" not in user  # Not something an account has.
    assert entra.send("GET", f"/scim/Users/{user['id']}") == (200, user)
    for text in (
        'userName eq "TEST1@example.test"',  # SCIM ignores the case of a userName.
        f'externalId eq "{sent["externalId"]}"',
        'emails[type eq "work"].value eq "test1@example.test"',
        f'id eq "{user["id"]}" and userName eq "test1@example.test"',
    ):
        assert entra.find(text) == [user]


def test_the_same_person_never_gets_two_accounts(entra):
    make(entra)
    for name in ("test1@example.test", "Test1@Example.Test"):
        status, told = entra.send("POST", "/scim/Users", person(name))
        assert (status, told["scimType"]) == (409, "uniqueness")
    assert entra.send("GET", "/scim/Users")[1]["totalResults"] == 1


def test_two_requests_at_once_make_one_account(entra):
    answers = []
    threads = [
        threading.Thread(
            target=lambda: answers.append(
                Client.send(
                    Client(entra.module, entra.port), "POST", "/scim/Users", person(), entra.token
                )[0]
            )
        )
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [201] + [409] * 7


def test_updates_in_the_form_entra_sends_today(entra):
    user = make(entra)
    status, changed = entra.patch(
        user,
        {"op": "Replace", "path": "displayName", "value": "Pvlo"},
        {"op": "Replace", "path": 'emails[type eq "work"].value', "value": "new@example.test"},
        {"op": "Replace", "path": "name.givenName", "value": "Gtfd"},
        {"op": "Add", "path": "externalId", "value": "Eqpj"},
    )
    assert status == 200
    assert changed["displayName"] == "Pvlo" and changed["externalId"] == "Eqpj"
    assert changed["name"] == {**user["name"], "givenName": "Gtfd"}
    assert changed["emails"] == [{"primary": True, "type": "work", "value": "new@example.test"}]
    assert changed["id"] == user["id"] and changed["meta"] != user["meta"]


def test_updates_in_the_form_entra_is_moving_to(entra):
    user = make(entra)
    status, changed = entra.patch(
        user,
        {
            "op": "replace",
            "value": {"displayName": "Bjfe", "name.familyName": "Unua", f"{USER}:active": False},
        },
    )
    assert (status, changed["displayName"], changed["active"]) == (200, "Bjfe", False)
    assert changed["name"]["familyName"] == "Unua"


@pytest.mark.parametrize(("off", "on"), [("False", "True"), (False, True)])
def test_leaving_disables_the_account_and_coming_back_enables_the_same_one(entra, off, on):
    user = make(entra)
    status, changed = entra.patch(user, {"op": "Replace", "path": "active", "value": off})
    assert (status, changed["active"]) == (200, False)
    # Entra looks for it by name when the person returns, so a disabled account must be found.
    (found,) = entra.find('userName eq "test1@example.test"')
    assert (found["id"], found["active"]) == (user["id"], False)
    changed = entra.patch(found, {"op": "Replace", "path": "active", "value": on})[1]
    assert (changed["id"], changed["active"]) == (user["id"], True)


def test_a_deleted_account_is_gone_and_its_name_can_be_used_again(entra):
    user = make(entra)
    assert entra.send("DELETE", f"/scim/Users/{user['id']}") == (204, None)
    assert entra.send("GET", f"/scim/Users/{user['id']}")[0] == 404
    assert entra.send("DELETE", f"/scim/Users/{user['id']}")[0] == 404
    assert make(entra)["id"] != user["id"]


def test_a_new_user_name_keeps_the_account_and_frees_the_old_name(entra):
    user, other = make(entra), make(entra, "test2@example.test")
    rename = {"op": "Replace", "path": "userName"}
    changed = entra.patch(user, {**rename, "value": "renamed@example.test"})[1]
    assert (changed["id"], changed["userName"]) == (user["id"], "renamed@example.test")
    status, told = entra.patch(other, {**rename, "value": "Renamed@example.test"})
    assert (status, told["scimType"]) == (409, "uniqueness")
    make(entra, "test1@example.test")
    assert entra.send("GET", "/scim/Users")[1]["totalResults"] == 3


def test_a_rename_cut_off_half_way_is_put_right(entra, table):
    user = make(entra)
    old = next(row for row in table.rows.items() if row[0][0] == "account")
    entra.patch(user, {"op": "Replace", "path": "userName", "value": "renamed@example.test"})
    table.rows[old[0]] = old[1]  # As if the app stopped before it removed the old name.
    (found,) = entra.send("GET", "/scim/Users")[1]["Resources"]
    assert (found["id"], found["userName"]) == (user["id"], "renamed@example.test")
    make(entra, "test1@example.test")


def test_an_update_is_tried_again_if_another_changed_the_account_meanwhile(entra, monkeypatch):
    user, accounts = make(entra), entra.module.ACCOUNTS
    usual, calls = accounts.table.replace, []

    def replace(partition, record, data):
        calls.append(1)
        if len(calls) == 1:  # Another request gets in first.
            usual(partition, record, {**record.data, "displayName": "From another"})
        return usual(partition, record, data)

    monkeypatch.setattr(accounts.table, "replace", replace)
    changed = entra.patch(user, {"op": "Replace", "path": "active", "value": False})[1]
    assert (changed["displayName"], changed["active"], len(calls)) == ("From another", False, 2)


@pytest.mark.parametrize(
    ("operation", "kind"),
    [
        ({"op": "Replace", "path": "userName", "value": ""}, "invalidValue"),
        ({"op": "Remove", "path": "userName"}, "invalidValue"),
        ({"op": "Replace", "path": "active", "value": "maybe"}, "invalidValue"),
        ({"op": "Replace", "path": "displayName", "value": ["x"]}, "invalidValue"),
        ({"op": "Replace", "path": "displayName", "value": "x" * 1025}, "invalidValue"),
        ({"op": "Add", "path": "nickName", "value": "Babs"}, "invalidPath"),
        ({"op": "Add", "path": f"{ENTERPRISE}:department", "value": "x"}, "invalidPath"),
        ({"op": "Move", "path": "active"}, "invalidSyntax"),
        ({"op": "Remove"}, "noTarget"),
        ("not an operation", "invalidSyntax"),
    ],
)
def test_an_update_the_app_cannot_make_changes_nothing(entra, operation, kind):
    user = make(entra)
    good = {"op": "Replace", "path": "displayName", "value": "Changed"}
    status, told = entra.patch(user, good, operation)
    assert (status, told["scimType"]) == (400, kind)
    assert entra.send("GET", f"/scim/Users/{user['id']}")[1] == user


def test_attributes_can_be_removed(entra):
    user = make(entra)
    changed = entra.patch(
        user,
        {"op": "Remove", "path": "externalId"},
        {"op": "Remove", "path": "name.formatted"},
        {"op": "Remove", "path": 'emails[type eq "work"].value'},
    )[1]
    assert "externalId" not in changed and "formatted" not in changed["name"]
    assert changed["emails"] == []


def test_a_new_user_needs_a_name_and_may_leave_the_rest_out(entra):
    status, told = entra.send("POST", "/scim/Users", {"schemas": [USER], "displayName": "x"})
    assert (status, told["scimType"]) == (400, "invalidValue")
    sparse = {"userName": "a", "externalId": None, "name": {"givenName": "A", "honorific": "Dr"}}
    status, user = entra.send("POST", "/scim/Users", sparse)
    assert (status, user["active"], user["name"]) == (201, True, {"givenName": "A"})


@pytest.mark.parametrize(
    "text",
    [
        "userName",
        'userName ne "x"',
        'userName eq "x',
        'userName eq "x" or userName eq "y"',
        'userName eq "x" and ',
        'displayName eq "x"',
        '"',
        r'userName eq "\q"',
    ],
)
def test_a_filter_the_app_does_not_know_is_refused_not_ignored(entra, text):
    make(entra)
    status, told = entra.send("GET", f"/scim/Users?filter={urllib.parse.quote(text)}")
    assert (status, told["scimType"]) == (400, "invalidFilter")


def test_accounts_are_listed_in_pages(entra, table):
    table.page = 2  # The table gives its own answers in parts too.
    made = [make(entra, f"user{n}@example.test")["id"] for n in range(5)]
    status, told = entra.send("GET", "/scim/Users?startIndex=2&count=3")
    assert (told["totalResults"], told["itemsPerPage"], told["startIndex"]) == (5, 3, 2)
    assert [user["id"] for user in told["Resources"]] == made[1:4]
    assert entra.send("GET", "/scim/Users?count=x")[0] == 400


def test_groups_are_not_provisioned_and_other_addresses_hold_nothing(entra):
    assert entra.send("POST", "/scim/Groups", {"displayName": "x"})[0] == 501
    assert entra.send("GET", "/scim/Nothing")[0] == 404
    assert entra.send("PATCH", "/scim/Users", {})[0] == 405
    assert entra.send("GET", "/scim/ServiceProviderConfig")[1]["patch"] == {"supported": True}
    (schema,) = entra.send("GET", "/scim/Schemas")[1]["Resources"]
    assert "userName" in [a["name"] for a in schema["attributes"]]


def test_a_body_that_is_not_json_or_is_too_long_is_refused(entra):
    assert entra.send("POST", "/scim/Users", ["x"])[1]["scimType"] == "invalidSyntax"
    assert entra.send("POST", "/scim/Users", person(displayName="x" * 70000))[0] == 413


# What outlives a restart, and what anyone may see.


def test_accounts_and_tokens_survive_a_restart(entra, start):
    user = make(entra)
    entra.patch(user, {"op": "Replace", "path": "active", "value": False})
    restarted = start()
    restarted.token = entra.token
    (found,) = restarted.find('userName eq "test1@example.test"')
    assert (found["id"], found["active"]) == (user["id"], False)
    assert restarted.send("POST", "/scim/Users", person())[0] == 409


def test_a_store_that_does_not_answer_is_never_taken_for_an_empty_one(entra, table):
    user = make(entra)
    table.down = True
    for method, path in (
        ("GET", "/scim/Users"),
        ("GET", f"/scim/Users/{user['id']}"),
        ("POST", "/scim/Users"),
        ("GET", "/scim"),
    ):
        assert entra.send(method, path, person())[0] == 503
    assert entra.ask()[0] == 503


def test_anyone_may_see_how_many_accounts_there_are_but_not_whose(entra):
    make(entra)
    user = make(entra, "test2@example.test")
    entra.patch(user, {"op": "Replace", "path": "active", "value": False})
    status, told = entra.send("GET", "/scim", token="")
    assert (status, told) == (
        200,
        {
            "app": "service-desk accounts",
            "connected": True,
            "accounts": {"active": 1, "disabled": 1},
        },
    )


def test_without_its_settings_the_endpoint_is_closed(start):
    bare = start(IDAC_SCIM_TABLE="")
    assert bare.send("GET", "/scim")[1] == {"app": "service-desk accounts", "connected": False}
    assert bare.send("GET", "/scim/Users")[0] == 404


def test_the_log_names_the_address_but_never_who_was_looked_up(entra, capsys):
    entra.find('userName eq "someone@example.test"')
    logged = capsys.readouterr().err
    assert "GET /scim/Users 200" in logged
    assert "someone" not in logged and entra.token not in logged
