# Phase 10: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phases 6 to 9 are not closed yet. Under the plan's rule for working ahead, Phase 10's code is written now, and it changes no tenant. The agent's file lists no tenant, and CI refuses one that does until that tenant has `idac-agent`. This guide records each step as it is done, and the steps still to come are listed in section 3. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 10 gives one AI agent its own identity in Microsoft Entra Agent ID, managed from a file like everything else. The agent works on its own against a small test tool. The tool, not the agent, decides what the agent may do: which actions, until which date, and which ones a person must approve first. Agent ID itself needs no license, so this phase uses none of the trials' days.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [The agent files](#2-the-agent-files) | 🔧 In review in pull request 81. The agent lists no tenant |
| 3 | [Still to do](#3-still-to-do) | ⏳ |
| 4 | [Problems found, and how they were fixed](#4-problems-found-and-how-they-were-fixed) | None yet |
| 5 | [Done when, and where it stands](#5-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Code for Phases 7 to 10 may be merged before Phase 6 closes, as long as merging it changes no tenant. Until its phase starts, it stays switched off, and the jobs that deploy today's changes never read its files. Phase 10 needs no license, so its tenant work can come after the trials end. It still waits for Phase 9 to close. The plan has said so since pull request 70.
- **Phase 10's code comes before the trials** (December 22, 2026). The plan made it optional. The engineer chose to write it once Phases 7 to 9 had theirs.

## 2. The agent files

🔧 **In review in pull request 81.** Two files describe the agent. Neither changes a tenant.

**`agents/ai-agent.json`** is the agent, checked against `schemas/agent.schema.json`:

| Field | What it says |
| --- | --- |
| `key` | Matches the file name. The blueprint, the principal, and the agent identity will be named after it |
| `purpose` | What the agent is for |
| `sponsor` | The person accountable for it, by account name in the environment file, such as `admin`. Entra lists them as the agent's sponsor |
| `technicalOwner` | A team, as in an application's file, never a person |
| `dataClassification` | The most sensitive data it may handle: `public`, `internal`, or `confidential` |
| `tools` | The only actions it may call, by name in `policies/agent-tools.json` |
| `reviewBy` | From this date the test tool refuses it, until the date is moved on |
| `expires` | From this date the test tool refuses it, and the next release turns off its identity |
| `lifecycle` | `active`, `retiring`, or `retired`, as for an application |
| `environments` | The tenants that have the agent. A tenant left out has none |

The file today:

```json
{
  "key": "ai-agent",
  "purpose": "Reads the sample service desk's open tickets and comments on them. It closes one only when a person approves",
  "sponsor": "admin",
  "technicalOwner": "identity-team",
  "dataClassification": "internal",
  "tools": ["tickets.read", "tickets.comment", "tickets.close"],
  "reviewBy": "2027-03-31",
  "expires": "2027-04-30",
  "lifecycle": "active",
  "environments": []
}
```

Nothing acts on the dates or the sponsor yet: the release does from the second piece of code, and the test tool from the third (section 3). The dates are placeholders. The tenant work sets them, including a near expiry to show that access ends on that day without a merge.

**`policies/agent-tools.json`** lists every action the test tool offers, checked against `schemas/agent-tools.schema.json`. The tool enforces these rules itself, so nothing an agent sends can change them:

| Action | Data | A person approves each call |
| --- | --- | --- |
| `tickets.read`: list the open tickets, and read one | internal | No |
| `tickets.comment`: add a comment to a ticket | internal | No |
| `tickets.close`: close a ticket | internal | Yes |
| `accounts.read`: list the accounts Entra provisioned into the sample app | confidential | No |

No agent is given `accounts.read`. It is there to be refused: the agent's classification is `internal`, so CI refuses it in the file, and the tool will refuse the call.

**What CI refuses:**

- an agent without a sponsor, a technical owner, a classification, tools, a review date, or an expiry date;
- a date that is not a real one, written as `2027-04-30`, or a review date after the expiry;
- a tool that `policies/agent-tools.json` does not list, or one that handles data more sensitive than the agent's classification;
- a tenant that has the agent without recording its sponsor in its environment file, or without recording `idac-agent` as `clientIds.agent`, which the setup script writes when it makes that identity;
- a key that is not its file's name, is an application's key, or starts with `idac-` or `drill-`. The blueprint is an application in Entra, so its name must not be confused with one of ours;
- any lifecycle but `active`, until Phase 9's tenant work starts.

CI does not refuse a date that has passed, so an unrelated change is never held up by it. Instead, once the next two pieces are built, the test tool refuses the agent from that day, and the next release turns off its identity.

**Why the agent has its own folder.** The plan's layout put the agent's file in `applications/`. The deploy stack reads every file there, and the jobs that deploy today's changes must not read a later phase's files. An agent is also not an application registration: its blueprint is made through Agent ID's own Graph calls, not by Terraform's application module. So it has its own folder and schema.

**By hand,** check the files the way CI does, from the repository folder:

```powershell
$env:PYTHONPATH = "src"
python -m entra_iac validate
```

It prints `OK` and the number of each kind of file, including `1 agent(s)`, or one `FAIL` line for each problem.

## 3. Still to do

**Code, before the tenant work:**

1. **`idac-agent` and the code that makes the agent.** The setup script makes `idac-agent` only for a tenant the agent's file lists. Python then makes the blueprint, its principal, the blueprint's federated credential, and the agent identity with its sponsor, and turns the identity off once the expiry has passed. The release runs it only for a tenant the agent's file lists. `idac-agent` asks for `AgentIdentityBlueprint.Create`, `AgentIdentityBlueprintPrincipal.Create`, and `AgentIdentity.ReadWrite.All`, which replacing a sponsor requires. [Create blueprint](https://learn.microsoft.com/en-us/graph/api/agentidentityblueprint-post?view=graph-rest-1.0), [Create agent identity](https://learn.microsoft.com/en-us/graph/api/agentidentity-post?view=graph-rest-1.0), [Add a sponsor](https://learn.microsoft.com/en-us/graph/api/agentidentity-post-sponsors?view=graph-rest-1.0)
2. **The test tool, and the agent.** The tool is part of the sample app, with its own application in Entra. `idac-consent` gives the agent identity the tool's role. The agent runs from a GitHub workflow, and the blueprint's federated credential trusts that workflow's token, so there is no secret. Before this piece starts, the engineer decides what plays the model: a stand-in that does whatever its input says, which shows that the tool holds even when the model is fully taken over, or a hosted model, which needs an API key and costs money.

**Tenant work, once Phase 9 is closed:** run the setup script with `idac-agent` in each tenant, list the tenants in the agent's file, and meet the done-when list in section 5.

**To find out in Dev,** because Microsoft's pages do not settle them:

| Question | If the answer is no |
| --- | --- |
| Does `AgentIdentityBlueprint.Create` cover the blueprint's federated credential? The setup guide asks for `AgentIdentityBlueprint.AddRemoveCreds.All`, and the credential's own page for `Application.ReadWrite.OwnedBy`. [Blueprint setup](https://learn.microsoft.com/en-us/entra/agent-id/create-blueprint?tabs=microsoft-graph-api), [Federated credential](https://learn.microsoft.com/en-us/graph/api/federatedidentitycredential-post?view=graph-rest-1.0) | Add `AgentIdentityBlueprint.AddRemoveCreds.All`, as the plan says |
| Can the blueprint's federated credential trust a GitHub Actions token? Microsoft's pages show only a managed identity | Run the agent in the sample app's Container Apps environment, with a managed identity of its own |
| Which claims in the agent identity's token tell the tool it is that agent? | The tool checks the token's application ID against the one recorded for the agent |
| How long does a token issued before the off switch keep working? | Nothing to fall back to: the delay is measured and recorded, as the plan asks |

## 4. Problems found, and how they were fixed

None yet.

## 5. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| The agent completes its task, and is refused an unrelated resource and any attempt to widen its own access | ⏳ Needs the test tool and the tenant work |
| Hostile instructions in its input cannot trigger an unauthorized tool call | ⏳ Needs the test tool and the tenant work |
| Replacing the sponsor and using the off switch both work, and the off switch is timed | ⏳ Needs the agent code and the tenant work |
| Access ends on the expiry date without a merge or a workflow run | ⏳ Needs the test tool and the tenant work |
| Every action can be traced to the agent | ⏳ Needs the test tool and the tenant work |

**Evidence still to collect:** an agent trust diagram, the tool's rules, allowed and refused calls, a sponsor change, and a retirement record.
