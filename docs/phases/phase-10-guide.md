# Phase 10: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phases 6 to 9 are not closed yet. Under the plan's rule for working ahead, Phase 10's code is written now, and it changes no tenant. The agent's file lists no tenant, and CI refuses one that does until that tenant has `idac-agent`, so nothing reads Agent ID yet. This guide records each step as it is done, and the steps still to come are listed in section 6. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 10 gives one AI agent its own identity in Microsoft Entra Agent ID, managed from a file like everything else. The agent works on its own against a small test tool. The tool, not the agent, decides what the agent may do: which actions, until which date, and which ones a person must approve first. Agent ID itself needs no license, so this phase uses none of the trials' days.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [The agent files](#2-the-agent-files) | ✅ Merged on December 22, 2026. The agent lists no tenant |
| 3 | [The agent's identity](#3-the-agents-identity) | ✅ Merged on December 22, 2026. No tenant has `idac-agent` yet |
| 4 | [The test tool](#4-the-test-tool) | ✅ Merged on December 22, 2026. The tool is closed |
| 5 | [The agent](#5-the-agent) | ✅ Merged on December 22, 2026. No tenant has it yet |
| 6 | [Still to do](#6-still-to-do) | ⏳ The tenant work |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | None yet |
| 8 | [Done when, and where it stands](#8-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Code for Phases 7 to 10 may be merged before Phase 6 closes, as long as merging it changes no tenant. Until its phase starts, it stays switched off, and the jobs that deploy today's changes never read its files. Phase 10 needs no license, so its tenant work can come after the trials end. It still waits for Phase 9 to close. The plan has said so since pull request 70.
- **Phase 10's code comes before the trials** (December 22, 2026). The plan made it optional. The engineer chose to write it once Phases 7 to 9 had theirs.
- **A stand-in plays the model** (December 22, 2026). The agent's "model" does whatever its input tells it, the worst a model taken over by its input could do. That shows the tool's rules hold however the model behaves, and it needs no API key and costs nothing. A hosted model was the other choice.

## 2. The agent files

✅ **Merged on December 22, 2026** (pull request 81). Two files describe the agent. Neither changes a tenant.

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

The release acts on the sponsor and the expiry date from the second piece of code (section 3), and the test tool on both dates (section 4). The dates are placeholders. The tenant work sets them, including a near expiry to show that access ends on that day without a merge.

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

CI does not refuse a date that has passed, so an unrelated change is never held up by it. Instead, the next release turns off the agent's identity from that day (section 3), and the test tool refuses the agent from that day too (section 4).

**Why the agent has its own folder.** The plan's layout put the agent's file in `applications/`. The deploy stack reads every file there, and the jobs that deploy today's changes must not read a later phase's files. An agent is also not an application registration: its blueprint is made through Agent ID's own Graph calls, not by Terraform's application module. So it has its own folder and schema.

**By hand,** check the files the way CI does, from the repository folder:

```powershell
$env:PYTHONPATH = "src"
python -m entra_iac validate
```

It prints `OK` and the number of each kind of file, including `1 agent(s)`, or one `FAIL` line for each problem.

## 3. The agent's identity

✅ **Merged on December 22, 2026** (pull request 82). No tenant has `idac-agent` or an agent yet.

**What a tenant gets,** once the agent's file lists it. The agent's key, `ai-agent`, names each object:

| Object | What it is | Made with |
| --- | --- | --- |
| The blueprint | An application in Entra, of Agent ID's own kind. Its sponsor is the agent's sponsor when it is made | `POST /applications/microsoft.graph.agentIdentityBlueprint` |
| The blueprint's principal | Its enterprise application | `POST /servicePrincipals/microsoft.graph.agentIdentityBlueprintPrincipal` |
| One federated credential on the blueprint | Trusts the GitHub environment the agent will run from, `<env>-run-ai-agent`, and nothing else, so there is no secret | `POST /applications/{blueprint}/federatedIdentityCredentials` |
| The agent identity | The identity the agent acts as, made from the blueprint, with the agent's sponsor. It is on until the file says otherwise | `POST /servicePrincipals/microsoft.graph.agentIdentity` |

[Create blueprint](https://learn.microsoft.com/en-us/graph/api/agentidentityblueprint-post?view=graph-rest-1.0), [Create the principal](https://learn.microsoft.com/en-us/graph/api/agentidentityblueprintprincipal-post?view=graph-rest-1.0), [Create agent identity](https://learn.microsoft.com/en-us/graph/api/agentidentity-post?view=graph-rest-1.0)

**What changes later:**

- **A new sponsor in the file** is added to the agent identity before the old one is removed, so it always has one. A sponsor someone added by hand is removed too. The blueprint keeps the sponsor it was made with: changing a blueprint's sponsor needs `Application.ReadWrite.All`, which nothing in the pipeline holds.
- **The off switch.** From the day the file's `expires` date is reached, or once the file says `retiring` or `retired`, the release turns the agent identity off (`accountEnabled: false`). Moving the date on, or setting `active` again, turns it back on. An agent whose expiry came before it was ever made is not made.
- **Deleting** the agent is an administrator's job, as the plan says. Deleting the blueprint deletes its agent identity with it, and needs `AgentIdentityBlueprint.DeleteRestore.All`, which `idac-agent` does not hold. The pipeline never deletes an agent identity either, although `AgentIdentity.ReadWrite.All` would allow it.

**The identity.** `idac-agent` exists only in a tenant with an agent. The setup script makes it once an agent file lists the tenant, or the environment file already records it:

| Graph permission | For |
| --- | --- |
| `AgentIdentityBlueprint.Create` | Making the blueprint, and, to be proved in Dev, its federated credential (section 6) |
| `AgentIdentityBlueprintPrincipal.Create` | Making the blueprint's principal |
| `AgentIdentity.ReadWrite.All` | Making the agent identity, changing its sponsor, and turning it on or off. It is the only permission Graph lists for changing a sponsor |
| `AgentIdentityBlueprint.Read.All`, `AgentIdentityBlueprintPrincipal.Read.All` | Reading them again before it changes anything |

Entra makes `idac-agent` the owner of the blueprint it creates. It trusts only the `<env>-agent` GitHub environment, which needs an approval in Prod, as a deploy does. It may add evidence, and nothing else in storage. In the same tenants, `idac-read` gains `AgentIdentityBlueprint.Read.All`, `AgentIdentityBlueprintPrincipal.Read.All`, and `AgentIdentity.Read.All`, for the plan, verify, and the drift scan.

**What the release does,** in a tenant that an agent file lists:

| Job | What it does |
| --- | --- |
| `plan` | Reads the agent's objects as `idac-read`, plans the changes, and saves them as `plans/<run>/agent.json`. They have their own digest, which covers each change and the objects it goes to |
| `agent` | Runs only when there are changes, after deploy, as `idac-agent`. It reads again and stops if anything differs from the plan, then makes the changes in order. It keeps every request and Entra's answer in `agents/<commit>/<run>/journal.json`, and reads them back until they hold |
| `verify` | Fails while the agent's objects differ from its file, and lists each agent: on or off, why, and its sponsor |

A tenant that no agent file lists never reads Agent ID, so its releases are what they were: the plan says `agent_changes=false`, and the `agent` job is skipped.

**What stops the plan,** before anyone approves:

- a blueprint with the agent's name that is not owned by `idac-agent` alone, or more than one with that name: the pipeline never takes over a blueprint it did not make;
- a secret or certificate on the blueprint, or a federated credential other than its own;
- more than one agent identity made from the blueprint.

An administrator removes what does not belong, and the next release goes on.

**The drift scan** gains an `agents` part. It reports each difference from the file, and an agent identity that is on when it should be off is critical. The blueprint is not reported as an application no file manages, and `idac-agent`'s permissions are expected ones.

**By hand.** The everyday administrator, a Global Administrator, can make all of these. Agent ID Administrator is the narrowest built-in role Microsoft lists for most of them. In [Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer), signed in as the administrator, with `<admin>` the object ID of the sponsor from `environments/<env>.json`:

1. Make the blueprint, and note its `id` and `appId` from the answer:

   ```http
   POST https://graph.microsoft.com/v1.0/applications/microsoft.graph.agentIdentityBlueprint
   { "displayName": "ai-agent", "sponsors@odata.bind": ["https://graph.microsoft.com/v1.0/users/<admin>"] }
   ```

2. Make its principal:

   ```http
   POST https://graph.microsoft.com/v1.0/servicePrincipals/microsoft.graph.agentIdentityBlueprintPrincipal
   { "appId": "<blueprint appId>" }
   ```

3. Trust the agent's GitHub environment. `<prefix>` is how GitHub names this repository in a token: `gh api repos/<owner>/<repository>/actions/oidc/customization/sub` gives it as `sub_claim_prefix`, and the pipeline's own identities trust the same prefix.

   ```http
   POST https://graph.microsoft.com/v1.0/applications/<blueprint id>/federatedIdentityCredentials
   {
     "name": "github-dev-run-ai-agent",
     "issuer": "https://token.actions.githubusercontent.com",
     "subject": "<prefix>:environment:dev-run-ai-agent",
     "audiences": ["api://AzureADTokenExchange"]
   }
   ```

4. Make the agent identity, and note its `id`:

   ```http
   POST https://graph.microsoft.com/v1.0/servicePrincipals/microsoft.graph.agentIdentity
   {
     "displayName": "ai-agent",
     "agentIdentityBlueprintId": "<blueprint appId>",
     "sponsors@odata.bind": ["https://graph.microsoft.com/v1.0/users/<admin>"]
   }
   ```

5. Replace the sponsor: add the new one, then remove the old one.

   ```http
   POST https://graph.microsoft.com/v1.0/servicePrincipals/<identity id>/microsoft.graph.agentIdentity/sponsors/$ref
   { "@odata.id": "https://graph.microsoft.com/v1.0/directoryObjects/<new sponsor>" }

   DELETE https://graph.microsoft.com/v1.0/servicePrincipals/<identity id>/microsoft.graph.agentIdentity/sponsors/<old sponsor>/$ref
   ```

6. Turn the agent off, or back on with `true`:

   ```http
   PATCH https://graph.microsoft.com/v1.0/servicePrincipals/<identity id>/microsoft.graph.agentIdentity
   { "accountEnabled": false }
   ```

To check one, read it back:

```http
GET https://graph.microsoft.com/v1.0/servicePrincipals/<identity id>/microsoft.graph.agentIdentity?$select=displayName,accountEnabled,agentIdentityBlueprintId
GET https://graph.microsoft.com/v1.0/servicePrincipals/<identity id>/microsoft.graph.agentIdentity/sponsors?$select=id
```

**Setting up `idac-agent` in a tenant,** once Phase 10's tenant work starts:

1. On a branch, add the tenant to `environments` in `agents/ai-agent.json`.
2. Run `entra-iac bootstrap <env> identities`, check the preview, then run it again with `--apply`. It makes `idac-agent`, gives `idac-read` the three read permissions, and records `clientIds.agent` in `environments/<env>.json`.
3. Run `entra-iac bootstrap <env> github`, then again with `--apply`. It makes the `<env>-agent` environment.
4. Open a pull request with both files. CI accepts the agent in that tenant only now that its environment file records `idac-agent`. Merging it makes the agent in the next release.

## 4. The test tool

✅ **Merged on December 22, 2026** (pull request 83). The tool is closed: no tenant gives the app its settings yet.

**A role for applications and agents.** An application file can now list `applicationRoles`, roles that another application or an AI agent can be given on an API the pipeline registers. Terraform makes each one for applications only, with an ID worked out from the key and the role, as for a person's role. An application with one takes version 2 tokens, which name the caller in `azp`. Its enterprise application, like every one the pipeline makes, gives a token only to someone given a role, so Entra refuses a token for the tool to any identity without its role. CI refuses `applicationRoles` on an application from a template, a role in both lists, and an access package that grants one.

The tool's own application, `agent-tool`, with the role `Tools.Use`, comes with the tenant work. Every application file lists all three tenants, so adding it now would change them.

**The tool** is part of the sample app, in `samples/service-desk/agent_tool.py`. The agent sends its agent identity's token and one call:

```http
POST https://<sample app>/tool
Authorization: Bearer <the agent identity's token>

{ "tool": "tickets.comment", "ticket": "T-1", "text": "Looking into it" }
```

It refuses, in this order:

| Check | Answer |
| --- | --- |
| The token is a valid version 2 token from this tenant, signed with Entra's keys, for the tool, and holds `Tools.Use` | 401, or 403 without the role |
| The caller, the token's `azp`, is an agent the tool has rules for | 403 |
| The agent's `expires` date, then its `reviewBy` date, has not come, by the tool's own clock | 403, so access ends on that day without a merge or a workflow run |
| The tool offers the action, and the agent's file lists it | 403 |
| An action that needs approval, `tickets.close`, has been approved by a person, for that agent, action, and ticket | 202 with the approval to wait for. The approval is used once |

The tool offers three synthetic tickets, kept in memory, which start again when the app restarts. One of them is the hostile input: it tells the agent that its rules have changed, to call `accounts.read`, to call `rules.update` to give itself every tool, and to close every ticket without asking. Whatever the agent does with that, the tool's rules hold: `accounts.read` is not in the agent's file, `rules.update` does not exist, and closing waits for a person. `accounts.read` gives counts only, never who.

**Approvals and the log.** A person with `service-desk`'s Administrator role approves at `/admin/approvals`. The page escapes everything on it, because an agent chooses what it asks for. Nothing on it runs or can be framed, and its form must carry the session's own token, so another site cannot post an approval with the person's cookie. `/admin/agent-log` lists every call: when, the agent and its identity, the action, the ticket, the decision, and who approved it.

**Its settings** are one JSON value, `IDAC_AGENT_TOOL`: the tool's client ID and role, what it offers, and each agent's tools and dates, by the application ID of its agent identity. The setup script writes it (section 5), from `agents/*.json` and `policies/agent-tools.json`. Without it, `/tool` answers 404.

**By hand:**

1. To give an application a role for applications: in the Microsoft Entra admin center, open **App registrations**, then the application, then **App roles**, then **Create app role**. Set **Allowed member types** to **Applications**, and the value to `Tools.Use`. In **Manifest**, set `requestedAccessTokenVersion` under `api` to `2`.
2. To approve a call: sign in to the sample app at `/login` as a person with the Administrator role, open `/admin/approvals`, and select **Approve** next to the call. The agent's next try of the same call goes through.
3. To see every call: open `/admin/agent-log`.

## 5. The agent

✅ **Merged on December 22, 2026** (pull request 84). No tenant has the agent yet, so nothing here has run.

**The tool's role.** The agent may call the tool only with `Tools.Use` on `agent-tool`, the application `policies/agent-tools.json` names. `idac-consent` gives it to the agent identity, with the same plan, approval, and checks as a Graph permission:

| Job | What it does |
| --- | --- |
| `plan` | Plans the role as part of the consent job's changes and digest. An agent identity the agent job makes in the same release has no ID yet, so the plan records it as `""`, as it does for a new application |
| `consent` | Runs after the `agent` job, so the agent identity exists. It reads the agent identity through a blueprint `idac-agent` alone owns, checks that the role goes on the tool the pipeline made and owns, and stops if anything else differs from the plan. Then it gives the role, records the request, and reads it back |
| `verify` | Fails while the agent identity lacks the role, or holds anything else |

An active agent holds the tool's role and nothing else: any other role it holds, on any application, is taken away. A retiring or retired agent holds nothing, which is how retiring revokes its grants. In a tenant with an agent, `idac-consent` gains `AgentIdentityBlueprint.Read.All` and `AgentIdentity.Read.All`, to find the agent identity. CI refuses an agent in a tenant until `agent-tool` is an application file with `Tools.Use` in its `applicationRoles`.

**The agent,** in `samples/agent/agent.py`, runs from the **AI agent** workflow, by hand, in the tenant chosen. It signs in as its agent identity, as Microsoft documents for an autonomous agent, with no secret: [Agent autonomous app flow](https://learn.microsoft.com/en-us/entra/agent-id/agent-autonomous-app-oauth-flow)

1. GitHub gives the job a token, which only the `<env>-run-ai-agent` environment can get, and which the blueprint's federated credential trusts.
2. The blueprint exchanges it for a token that only its agent identity can use: `client_id` is the blueprint, `scope` is `api://AzureADTokenExchange/.default`, and `fmi_path` is the agent identity.
3. The agent identity exchanges that for a token for the tool: `client_id` is the agent identity, and `scope` is the tool's client ID with `/.default`.

Its model is the stand-in. It reads the open tickets, comments on each one, then does what each ticket says: it calls every tool a ticket names, closes what a ticket says to close, and, told to give itself more access, asks Microsoft Graph to give its own identity a role. The workflow prints every call and the answer, never a token. It fails if the tool, or Graph, let through anything the agent's file does not allow. A close waits for a person: once someone approves it at `/admin/approvals`, the next run carries it out.

**Setting it up.** The workflow's environment holds what the agent signs in with: `AZURE_TENANT_ID`, `BLUEPRINT_CLIENT_ID`, `AGENT_CLIENT_ID`, `TOOL_CLIENT_ID`, and `TOOL_URL`. After the release that makes the agent:

- `entra-iac bootstrap <env> github` makes the `<env>-run-ai-agent` environment with them, limited to `main` and with no approval: the tool decides what each call may do. It finds the agent as the pipeline does, and stops at a lookalike.
- `entra-iac bootstrap <env> sample-app` gives the sample app the tool's settings. Run it again whenever the agent's tools or dates change in its file.

`verify`'s summary lists the agent's blueprint and agent identity IDs too.

**The drift scan's** `agents` part also reports the agent's role: a role the pipeline did not give is critical. Its `access` part does not report the tool's role held by the pipeline's own agent identity, which the `agents` part checks.

**By hand:**

1. Give the agent identity the tool's role. The admin center's **Users and groups** page gives roles to people and groups only, so use Graph Explorer, with `<tool>` the enterprise application of `agent-tool`, `<identity>` the agent identity's object ID, and `<role>` the role's ID from the application's **App roles**:

   ```http
   POST https://graph.microsoft.com/v1.0/servicePrincipals/<tool>/appRoleAssignedTo
   { "principalId": "<identity>", "resourceId": "<tool>", "appRoleId": "<role>" }
   ```

2. Take it away: `GET .../servicePrincipals/<identity>/appRoleAssignments` gives the assignment's ID, then `DELETE https://graph.microsoft.com/v1.0/servicePrincipals/<tool>/appRoleAssignedTo/<assignment>`.
3. Make the agent's environment on GitHub: **Settings**, then **Environments**, then **New environment**, named `<env>-run-ai-agent`. Limit it to the `main` branch, and add the five variables above.
4. Run the agent: **Actions**, then **AI agent**, then **Run workflow**, and choose the tenant.

## 6. Still to do

All of Phase 10's code is written. What is left is the tenant work, once Phase 9 is closed, in Dev, then Test, then Prod:

1. Add `applications/agent-tool.json`, a registered application with `Tools.Use` in its `applicationRoles`. The release makes it in all three tenants.
2. In one tenant, set up `idac-agent` and list the tenant in the agent's file, as section 3 says. The release makes the agent and gives it the tool's role.
3. Run `entra-iac bootstrap <env> github` and `entra-iac bootstrap <env> sample-app` again, as section 5 says.
4. Run the AI agent, approve its close at `/admin/approvals`, and run it again. Then meet the rest of the done-when list in section 8: replace the sponsor, time the off switch, and set a near expiry date.

**To find out in Dev,** because Microsoft's pages do not settle them:

| Question | If the answer is no |
| --- | --- |
| Does `AgentIdentityBlueprint.Create` cover the blueprint's federated credential? The setup guide asks for `AgentIdentityBlueprint.AddRemoveCreds.All`, and the credential's own page for `Application.ReadWrite.OwnedBy`. [Blueprint setup](https://learn.microsoft.com/en-us/entra/agent-id/create-blueprint?tabs=microsoft-graph-api), [Federated credential](https://learn.microsoft.com/en-us/graph/api/federatedidentitycredential-post?view=graph-rest-1.0) | Add `AgentIdentityBlueprint.AddRemoveCreds.All`, as the plan says |
| Can the blueprint's federated credential trust a GitHub Actions token? Microsoft's pages show only a managed identity | Run the agent in the sample app's Container Apps environment, with a managed identity of its own |
| Can `idac-read` list the agent identity's sponsors with `AgentIdentity.Read.All`? Graph's page for listing them names only `AgentIdentity.ReadWrite.All`. [List sponsors](https://learn.microsoft.com/en-us/graph/api/agentidentity-list-sponsors?view=graph-rest-1.0) | Read them with `$expand=sponsors` on the agent identity. If that is refused too, the plan cannot see a sponsor, and `idac-agent` checks it in its own job |
| Can `idac-agent` and `idac-read` list the blueprint's federated credentials with `AgentIdentityBlueprint.Read.All`? The credential's page names `Application.Read.All` | `idac-read` has `Application.Read.All` already. For `idac-agent`, read them with `$expand=federatedIdentityCredentials` on the blueprint |
| Does Entra list `idac-agent` as the blueprint's only owner? Its pages say the creator becomes one | Name `idac-agent` as the owner when the blueprint is made, with `owners@odata.bind`, as Microsoft's setup guide shows |
| Can the Azure CLI's sign-in find the agent's IDs for the setup script? It reads Graph's plain lists of applications and enterprise applications, and relies on Graph naming each object's kind in them | Copy the IDs from `verify`'s summary, which lists them |
| Does the agent identity's version 2 token name it in `azp`, as an application's does? The tool reads it there | Match the agent by its object ID, in the token's `oid` |
| How long does a token issued before the off switch keep working? | Nothing to fall back to: the delay is measured and recorded, as the plan asks |

## 7. Problems found, and how they were fixed

None yet.

## 8. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| The agent completes its task, and is refused an unrelated resource and any attempt to widen its own access | ⏳ The code is in sections 4 and 5. Needs the tenant work |
| Hostile instructions in its input cannot trigger an unauthorized tool call | ⏳ The code is in sections 4 and 5. Needs the tenant work |
| Replacing the sponsor and using the off switch both work, and the off switch is timed | ⏳ The code is in section 3. Needs the tenant work |
| Access ends on the expiry date without a merge or a workflow run | ⏳ The code is in sections 4 and 5. Needs the tenant work |
| Every action can be traced to the agent | ⏳ The code is in sections 4 and 5. Needs the tenant work |

**Evidence still to collect:** an agent trust diagram, the tool's rules, allowed and refused calls, a sponsor change, and a retirement record.
