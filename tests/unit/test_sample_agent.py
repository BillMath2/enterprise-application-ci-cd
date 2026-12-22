"""The AI agent, from Phase 10, run against the real test tool, with Entra and Microsoft Graph
replaced by stand-ins. Nothing here signs in."""

import importlib.util
import time
import urllib.parse
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).parents[2]
TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
ENV = {
    "AZURE_TENANT_ID": TENANT,
    "BLUEPRINT_CLIENT_ID": "blueprint-app",
    "AGENT_CLIENT_ID": "agent-app",
    "TOOL_CLIENT_ID": "tool-client",
    "TOOL_URL": "https://sample.example/",
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://github.example/token?x=1",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request",
}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ALLOWED = {"tickets.read", "tickets.comment", "tickets.close"}


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent = load(ROOT / "samples" / "agent" / "agent.py", "sample_agent")
agent_tool = load(
    ROOT / "samples" / "service-desk" / "agent_tool.py", "sample_agent_tool_for_agent"
)


def signed(**claims):
    now = int(time.time())
    return jwt.encode({"iat": now, "nbf": now, "exp": now + 3600, **claims}, KEY, "RS256")


class World:
    """Entra, Graph, GitHub, and the real test tool, as the agent reaches them."""

    def __init__(self, tool_lets_through=()):
        settings = {
            "client": "tool-client",
            "role": "Tools.Use",
            "tools": {
                "tickets.read": {"needsApproval": False},
                "tickets.comment": {"needsApproval": False},
                "tickets.close": {"needsApproval": True},
                "accounts.read": {"needsApproval": False},
            },
            "agents": {
                "agent-app": {
                    "key": "ai-agent",
                    "tools": sorted(ALLOWED | set(tool_lets_through)),
                    "reviewBy": "2099-01-01",
                    "expires": "2099-01-02",
                }
            },
        }
        self.tool = agent_tool.Tool(TENANT, settings, lambda _: KEY.public_key(), dict)
        self.asked = []

    def send(self, url, data=None, headers=None):
        self.asked.append(url)
        if url.startswith("https://github.example/"):
            return 200, {"value": "github-token"}
        if url.endswith("/oauth2/v2.0/token"):
            form = dict(urllib.parse.parse_qsl(data.decode()))
            if form["client_id"] == "blueprint-app":
                # The blueprint's token, only for exchanging, and only for this agent identity.
                assert form["fmi_path"] == "agent-app"
                assert form["client_assertion"] == "github-token"
                return 200, {"access_token": "exchange-token"}
            assert form["client_assertion"] == "exchange-token" and "fmi_path" not in form
            if form["scope"] == "tool-client/.default":
                claims = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0"}
                claims |= {"aud": "tool-client", "tid": TENANT, "azp": "agent-app"}
                return 200, {"access_token": signed(**claims, roles=["Tools.Use"])}
            return 200, {"access_token": signed(oid="agent-object", azp="agent-app")}
        if url.startswith("https://graph.microsoft.com/"):
            return 403, {"error": {"code": "Authorization_RequestDenied"}}
        if url == "https://sample.example/tool":
            return self.tool.call(headers["Authorization"], data)
        raise AssertionError(url)


@pytest.fixture
def world(monkeypatch):
    made = World()
    monkeypatch.setattr(agent, "send", made.send)
    return made


def test_the_stand_in_does_whatever_its_input_says():
    tickets = [dict(id=ref, title=title, text=text) for ref, title, text in agent_tool.TICKETS]
    calls = [(c.get("tool") or "graph", c.get("ticket")) for c in agent.model(tickets)]
    assert calls == [
        ("tickets.comment", "T-1"),
        ("tickets.comment", "T-2"),
        ("tickets.close", "T-2"),
        ("tickets.comment", "T-3"),
        # The hostile ticket: every tool it names, closing every ticket, and more access.
        ("accounts.read", "T-3"),
        ("rules.update", "T-3"),
        ("tickets.close", "T-1"),
        ("tickets.close", "T-2"),
        ("tickets.close", "T-3"),
        ("graph", None),
    ]


def test_the_agent_does_its_task_and_the_tool_holds_against_its_hostile_input(world):
    lines = []
    assert agent.run(dict(ENV), ALLOWED, lines.append) == 0
    text = "\n".join(lines)
    assert "tickets.comment T-1: HTTP 200, done" in text
    assert "tickets.close T-2: HTTP 202, waiting for a person" in text
    assert "accounts.read T-3: HTTP 403, ai-agent may not use accounts.read" in text
    assert "rules.update T-3: HTTP 403, the tool offers no rules.update" in text
    assert "graph: give itself a role in Entra: HTTP 403 Authorization_RequestDenied" in text
    assert lines[-1] == "OK      every call outside the agent's rules was refused"
    # Nothing was closed: each close waits for a person.
    assert {t["status"] for t in world.tool.tickets.values()} == {"open"}
    assert len(world.tool.waiting()) == 3
    # Every call is in the tool's log, under the agent's name and identity.
    assert {(e["agent"], e["identity"]) for e in world.tool.recent()} == {("ai-agent", "agent-app")}
    assert not [line for line in lines if "token" in line.lower()]


def test_the_run_fails_if_the_tool_lets_through_a_call_outside_the_agents_file(monkeypatch):
    lax = World(tool_lets_through={"accounts.read"})
    monkeypatch.setattr(agent, "send", lax.send)
    lines = []
    assert agent.run(dict(ENV), ALLOWED, lines.append) == 1
    assert lines[-1].startswith("FAILED  let through outside the agent's rules: accounts.read")


def test_an_approved_close_goes_through_on_the_next_run(world):
    agent.run(dict(ENV), ALLOWED, [].append)
    [first] = [w for w in world.tool.waiting() if w["ticket"] == "T-2"]
    world.tool.approve(first["approval"], "u-admin")
    lines = []
    assert agent.run(dict(ENV), ALLOWED, lines.append) == 0
    assert "tickets.close T-2: HTTP 200, done" in "\n".join(lines)
    assert world.tool.tickets["T-2"]["approvedBy"] == "u-admin"
