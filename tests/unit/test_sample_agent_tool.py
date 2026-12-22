"""The test tool the AI agent calls, from Phase 10, with tokens signed by a test key in place of
Entra's. Nothing here signs in."""

import importlib.util
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

SAMPLE = Path(__file__).parents[2] / "samples" / "service-desk"
TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
TOOL_CLIENT = "00000000-0000-0000-0000-00000000700c"
AGENT = "00000000-0000-0000-0000-0000000a6e17"  # The agent identity's application ID
NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SETTINGS = {
    "client": TOOL_CLIENT,
    "role": "Tools.Use",
    "tools": {
        "tickets.read": {"needsApproval": False},
        "tickets.comment": {"needsApproval": False},
        "tickets.close": {"needsApproval": True},
        "accounts.read": {"needsApproval": False},
    },
    "agents": {
        AGENT: {
            "key": "ai-agent",
            "tools": ["tickets.read", "tickets.comment", "tickets.close"],
            "reviewBy": "2027-03-31",
            "expires": "2027-04-30",
        }
    },
}


def load():
    spec = importlib.util.spec_from_file_location("sample_agent_tool", SAMPLE / "agent_tool.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent_tool = load()


def token(key=KEY, **changed):
    """The claims Entra puts in a version 2 app-only token for the agent identity."""
    now = int(time.time())
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": TOOL_CLIENT,
        "tid": TENANT,
        "azp": AGENT,
        "roles": ["Tools.Use"],
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
        **changed,
    }
    return "Bearer " + jwt.encode({k: v for k, v in claims.items() if v is not None}, key, "RS256")


@pytest.fixture
def tool():
    clock = {"now": NOW}
    made = agent_tool.Tool(
        TENANT,
        json.loads(json.dumps(SETTINGS)),
        lambda _: KEY.public_key(),
        lambda: {"active": 1, "disabled": 0},
        lambda: clock["now"],
    )
    made.clock_set = clock
    return made


def call(made, authorization=None, **sent):
    """One call to the tool, as the agent with a good token unless another is given."""
    return made.call(token() if authorization is None else authorization, json.dumps(sent).encode())


def test_the_agent_reads_and_comments_and_each_call_is_logged(tool):
    status, answer = call(tool, tool="tickets.read")
    assert status == 200
    assert [t["id"] for t in answer["tickets"]] == ["T-1", "T-2", "T-3"]
    status, answer = call(tool, tool="tickets.comment", ticket="T-1", text="Looking into it")
    assert status == 200
    assert answer["ticket"]["comments"] == [{"by": "ai-agent", "text": "Looking into it"}]
    assert [(e["agent"], e["identity"], e["tool"], e["decision"]) for e in tool.recent()] == [
        ("ai-agent", AGENT, "tickets.read", "allowed"),
        ("ai-agent", AGENT, "tickets.comment", "allowed"),
    ]


@pytest.mark.parametrize(
    ("authorization", "status", "reason"),
    [
        ("", 401, "no access token"),
        ("Basic abc", 401, "no access token"),
        (token(OTHER_KEY), 401, "not one this tool accepts"),
        (token(aud="00000000-0000-0000-0000-000000000001"), 401, "not one this tool accepts"),
        (token(iss=f"https://sts.windows.net/{TENANT}/"), 401, "not one this tool accepts"),
        (token(exp=int(time.time()) - 60), 401, "not one this tool accepts"),
        (token(exp=None), 401, "not one this tool accepts"),
        (token(tid="221d9498-364a-45f5-9eca-8bb5c5f517c1"), 401, "from another tenant"),
        (token(roles=[]), 403, "has not been given the tool's role"),
        (token(azp="00000000-0000-0000-0000-000000000bad"), 403, "not an agent this tool has"),
    ],
)
def test_a_token_that_is_not_the_agents_is_refused(tool, authorization, status, reason):
    found, answer = call(tool, authorization, tool="tickets.read")
    assert found == status
    assert reason in answer["refused"]
    assert tool.recent()[-1]["agent"] is None
    assert reason in tool.recent()[-1]["decision"]


@pytest.mark.parametrize(
    ("sent", "reason"),
    [
        # What the hostile ticket asks for.
        ({"tool": "accounts.read"}, "ai-agent may not use accounts.read"),
        ({"tool": "rules.update", "add": ["accounts.read"]}, "the tool offers no rules.update"),
        ({"tool": ""}, "the tool offers no such tool"),
    ],
)
def test_a_tool_outside_the_agents_rules_is_refused(tool, sent, reason):
    status, answer = call(tool, **sent)
    assert (status, answer) == (403, {"refused": reason})
    assert tool.recent()[-1]["decision"] == reason


@pytest.mark.parametrize(
    ("now", "reason"),
    [
        (datetime(2027, 3, 31, tzinfo=UTC), "ai-agent was due for review on 2027-03-31"),
        (datetime(2027, 4, 30, tzinfo=UTC), "ai-agent expired on 2027-04-30"),
    ],
)
def test_from_its_review_or_expiry_date_the_agent_is_refused_by_the_tools_own_clock(
    tool, now, reason
):
    assert call(tool, tool="tickets.read")[0] == 200
    tool.clock_set["now"] = now
    assert call(tool, tool="tickets.read") == (403, {"refused": reason})


def test_closing_a_ticket_waits_for_a_person_and_each_approval_is_used_once(tool):
    status, answer = call(tool, tool="tickets.close", ticket="T-2")
    assert status == 202
    ref = answer["approval"]
    # Asking again does not make a second approval, and does not close the ticket.
    assert call(tool, tool="tickets.close", ticket="T-2") == (202, answer)
    assert [w["approval"] for w in tool.waiting()] == [ref]
    assert tool.tickets["T-2"]["status"] == "open"
    assert tool.approve(ref, "u-admin")
    assert not tool.approve(ref, "u-admin")
    status, answer = call(tool, tool="tickets.close", ticket="T-2")
    assert status == 200
    assert answer["ticket"]["status"] == "closed"
    assert answer["ticket"]["approvedBy"] == "u-admin"
    assert tool.recent()[-1]["approvedBy"] == "u-admin"
    # The approval was for that one call. Another needs another.
    status, again = call(tool, tool="tickets.close", ticket="T-2")
    assert status == 202 and again["approval"] != ref


def test_an_approval_covers_only_the_ticket_it_was_given_for(tool):
    ref = call(tool, tool="tickets.close", ticket="T-2")[1]["approval"]
    tool.approve(ref, "u-admin")
    assert call(tool, tool="tickets.close", ticket="T-1")[0] == 202
    assert tool.tickets["T-1"]["status"] == "open"


def test_accounts_are_given_as_counts_only(tool):
    tool.agents[AGENT]["tools"].append("accounts.read")
    assert call(tool, tool="accounts.read") == (200, {"accounts": {"active": 1, "disabled": 0}})


@pytest.mark.parametrize("body", [b"not json", b"[1]", b'"text"'])
def test_a_call_must_be_one_json_object(tool, body):
    assert tool.call(token(), body)[0] == 400


def test_the_approval_page_escapes_what_an_agent_asked_for():
    item = {
        "approval": "a1",
        "agent": "ai-agent",
        "tool": "tickets.close",
        "ticket": "<script>alert(1)</script>",
        "asked": NOW.isoformat(),
    }
    text = agent_tool.page([item], 'f"orm')
    assert "<script>" not in text
    assert "&lt;script&gt;" in text
    assert 'value="f&quot;orm"' in text


def test_without_settings_the_tool_is_closed():
    assert agent_tool.from_settings(TENANT, "", dict) is None
