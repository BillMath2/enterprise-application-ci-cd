# Architecture

Applications are described in files. A merge to `main` releases them to three Entra tenants in turn: Dev, then Test, then Prod. Nothing stores a password or key. Each job signs in with a short-lived GitHub token that one identity in one tenant has been told to trust.

## How a change reaches the tenants

```mermaid
flowchart TB
  subgraph GH["GitHub repository"]
    PR["Pull request<br/>checks only, never signs in"] -->|"merge once the ci check passes"| MAIN["main"]
    MAIN -->|"every merge"| REL["Release workflow"]
  end
  REL --> DEV["Dev<br/>plan, deploy, grant and policies, verify, check"]
  DEV -->|"only if verified and checked"| TEST["Test<br/>plan, deploy, your approvals, grant and policies, verify, check"]
  TEST -->|"only if verified and checked"| PROD["Prod<br/>plan, your approval, deploy, your approvals, grant and policies, verify, check"]
```

| Step | Signs in as | Does |
| --- | --- | --- |
| Plan | `idac-read` | Works out the changes, checks them against the rules in `policies/`, and saves the plan to evidence. It also reads every Graph grant of every managed application, and stops if any read fails or it finds a grant the pipeline does not manage. Then it plans the Conditional Access policies |
| Deploy | `idac-deploy` | Runs only when there is something to change. Plans again, stops if anything differs or the plan is over 24 hours old, refuses an older commit, records its start, applies, and records its finish |
| Grant | `idac-consent` | Runs only when there are Graph permissions to grant or revoke. In Test and Prod it waits for an approval first. Checks the plan again, refuses a blocked or unlisted permission even if CI passed it, records every request, and reads the grants back |
| Policies | `idac-policy` | Runs only when a Conditional Access policy changes, after deploy and beside the grant step. In Test and Prod it waits for an approval first. Plans again, stops if anything differs or the plan is over 24 hours old, refuses an older commit, refuses a policy that would start already on or does not exclude the emergency group, records its start, applies, and records its finish |
| Verify | `idac-read` | Always runs. Nothing may be left to change. Each application must exist once, have no secrets, and have only the pipeline as its owner, and so must its enterprise application, which must also require assignment. It may trust only the managed identity its file names, and must hold exactly the grants its file asks for. It prints each application's IDs in that tenant. Once the tenant has a policy in report-only or on, it asks What If which policies apply to each sign-in in `policies/what-if.json`, and fails unless they are the ones the file expects |
| Check | Nobody | Runs each application's own check scripts. The job cannot sign in to any tenant, so a script reaches its application from outside. The tenant counts as verified only when these pass |

Each tenant has its own queue, so only one release runs in a tenant at a time and none is cancelled. A tenant starts only after the one before it reports `verified`, which needs its checks to pass. In Prod, the deploy step waits for an approval that administrators cannot bypass, and in Test and Prod so do the grant and policy steps.

## Inside one tenant

```mermaid
flowchart LR
  subgraph GH["GitHub"]
    RJ["plan and verify jobs<br/>environment dev-read, test-read or prod-read"]
    DJ["deploy job<br/>environment dev, test or prod"]
    CJ["grant job<br/>environment dev-consent, test-consent or prod-consent"]
    PJ["policy job<br/>environment dev-policy, test-policy or prod-policy"]
    KJ["check job<br/>cannot sign in"]
  end
  subgraph T["Entra tenant"]
    R["idac-read"]
    W["idac-deploy"]
    C["idac-consent"]
    P["idac-policy"]
    CA["Conditional Access policies"]
    APPS["Applications and their enterprise applications<br/>owned by idac-deploy"]
    GR["Graph permissions granted<br/>to the managed applications"]
    ALL["All applications and enterprise applications"]
    subgraph SA["Storage account"]
      SB[("state-bootstrap")]
      SD[("state-deploy")]
      SP[("state-policy")]
      EV[("evidence<br/>unchangeable for 90 days")]
    end
    SAMPLE["Sample app on Container Apps<br/>signs in as service-desk with a managed identity"]
  end
  RJ -->|"GitHub token"| R
  DJ -->|"GitHub token"| W
  CJ -->|"GitHub token"| C
  PJ -->|"GitHub token"| P
  KJ -->|"HTTPS, from outside"| SAMPLE
  R -->|"read, with grants"| ALL
  C -->|"grant and revoke"| GR
  W -->|"create and change"| APPS
  P -->|"create and change"| CA
  R -->|"read"| CA
  R -->|"read"| SD
  W -->|"read and write"| SD
  P -->|"read"| SD
  R -->|"read"| SP
  P -->|"read and write"| SP
  R -->|"add"| EV
  W -->|"add"| EV
  C -->|"add"| EV
  P -->|"add"| EV
```

`state-bootstrap` holds the state of the identities themselves. Only the administrator can open it.

Each tenant also has a rule of its own, set by an administrator: Entra refuses any new client secret, and any certificate longer than a year, on an application or enterprise application made after December 10, 2026. That covers everything the pipeline owns. Entra enforces it, so it holds even for an administrator, or for a job that gets past the pipeline's checks.

## Applications in each tenant

An app registration defines an application. Its enterprise application, which Microsoft Graph calls a service principal, is that application's presence in one tenant: people are given access to it, and later phases attach permissions, single sign-on, and provisioning to it. Each file in `applications/` gives every tenant one of each.

```mermaid
flowchart LR
  subgraph REPO["applications/ in the repository"]
    F1["service-desk.json<br/>createdFrom: registration"]
    F2["saml-demo.json<br/>createdFrom: gallery"]
    F3["service-desk-scim.json<br/>createdFrom: nonGallery"]
  end
  subgraph T["Each tenant: Dev, Test and Prod"]
    A1["service-desk<br/>app registration"] --> E1["service-desk<br/>enterprise application"]
    A2["saml-demo<br/>app registration"] --- E2["saml-demo<br/>enterprise application"]
    A3["service-desk-scim<br/>app registration"] --- E3["service-desk-scim<br/>enterprise application"]
  end
  F1 -->|"Terraform creates the registration,<br/>then its enterprise application"| A1
  F2 -->|"Entra makes both from the<br/>Microsoft Entra SAML Toolkit template"| A2
  F3 -->|"Entra makes both from the<br/>non-gallery template"| A3
```

| Every object | Rule |
| --- | --- |
| App registration | Owned by `idac-deploy` alone. Its note holds `idac:` and the file's name, so a run can find a copy that Terraform did not record |
| Enterprise application | Owned by `idac-deploy` alone, and listed under **Enterprise applications** in the admin center. Assignment is required, so nobody can sign in until they are given access |
| Either, in each tenant | Has its own IDs. The same file gives Dev, Test, and Prod different objects, listed in the [Phase 2 guide](phases/phase-2-guide.md#2-enterprise-applications) |

For an application made from a template, one call makes both halves, so Terraform never creates either half by itself. It asks Entra to make the pair, then takes over the enterprise application that Entra made. A template also sets a home page, sign-in addresses, a token version, and tags of its own. Terraform writes those as it takes the pair over, so [`templates.json`](../terraform/modules/application/templates.json) records each template's values and Terraform writes them back; a drill checks that the templates still set them. Terraform leaves the template's roles and `user_impersonation` scope as they are, because no file describes them yet.

## Sign-in

The sample app in each tenant serves both protocols, from one container on Azure Container Apps:

| Application | Protocol | Pages | Who gets in |
| --- | --- | --- | --- |
| `service-desk` | OIDC: the authorization code flow with PKCE, through MSAL. Its credential is the app's managed identity, so it has no secret | `/login`, then `/me`, `/agent` and `/admin`, by role | People given a role on its enterprise application |
| `saml-demo` | SAML, signed with the certificate its file marks active. The page accepts only certificates it trusts, by thumbprint | `/saml/login`, then `/saml/me` | People given access to its enterprise application |
| The test tool, from Phase 10 | The AI agent's version 2 access token, checked against Entra's signing keys. The tool's own rules decide each call | `/tool` for the agent. `/admin/approvals` and `/admin/agent-log` for people with `service-desk`'s Administrator role | Only the agent identity given the tool's role. The tool is closed until the setup script gives the app its settings |

Each application's own check runs after every release, in each tenant, without signing anyone in. Signing in as a person is tested by hand, because automating it would mean weakening MFA. The [Phase 4 guide](phases/phase-4-guide.md) shows each sign-in step by step, and the [rollover runbook](runbooks/rotate-a-saml-certificate.md) shows how `saml-demo`'s certificate is replaced without a failed sign-in.

## Provisioning

`service-desk-scim` keeps the sample app's accounts in step with who is given access to it, over SCIM 2.0. Provisioning is on in Dev and Test, and off in Prod.

```mermaid
flowchart LR
  subgraph T["Entra, in one tenant"]
    J["service-desk-scim's provisioning job<br/>made, mapped, tested and started by idac-deploy"]
    S["Its saved settings: endpoint, scope, deletion limit,<br/>and a secret that only Entra holds"]
  end
  subgraph A["Sample app, in the same tenant"]
    TK["/scim/token"]
    US["/scim/Users"]
    TB[("Table Storage<br/>accounts, and the hashes of tokens")]
  end
  S -.- J
  J -->|"1. client identifier and secret"| TK
  TK -->|"2. a token that lasts an hour"| J
  J -->|"3. create, update and disable accounts, with the token"| US
  TK --> TB
  US --> TB
```

- **What is sent.** Only users given access, with the 8 attributes the file lists, and no groups. An account is disabled, not deleted, when its user loses access. A cycle that would remove more than 2 accounts stops instead.
- **How Entra signs in.** With a client identifier and a secret, for a token that lasts an hour. Each tenant has its own secret. An administrator's setup makes it, Entra holds it and never shows it, and the app keeps only its hash. This is the project's one stored secret: Entra does not offer workload identity federation for a custom application's provisioning. It belongs to the provisioning settings, not to any identity or application, so the tenant's rule against client secrets does not cover it.
- **What the pipeline does.** It never saves the connection. Every plan checks the saved settings, and deploy starts a job only after Entra's connection test passes.

The [Phase 5 guide](phases/phase-5-guide.md) shows each part step by step, and the [provisioning runbook](runbooks/provisioning.md) shows how to connect a tenant, replace its secret, and recover a job.

## Trust

A job asks GitHub for a token, and Entra exchanges it for one of its own only if every value below matches. There are twelve trusts: four identities in each of the three tenants.

| Value | Must be |
| --- | --- |
| Issuer | `https://token.actions.githubusercontent.com` |
| Audience | `api://AzureADTokenExchange` |
| Subject | `repo:BillMath2@214894313/enterprise-application-ci-cd@1491718364:environment:<name>` |

The subject names the owner and the repository by their permanent IDs, so a renamed or recreated repository with the same name does not match. It ends with an environment, so only a job in that environment can use the identity:

| GitHub environment | Identity | Branches | Approval |
| --- | --- | --- | --- |
| `dev-read`, `test-read`, `prod-read` | `idac-read` in that tenant | `main` only | None |
| `dev`, `test` | `idac-deploy` in that tenant | `main` only | None |
| `prod` | `idac-deploy` in Prod | `main` only | The repository owner. Administrators cannot bypass it |
| `dev-consent` | `idac-consent` in Dev | `main` only | None |
| `test-consent`, `prod-consent` | `idac-consent` in that tenant | `main` only | The repository owner. Administrators cannot bypass it |
| `dev-policy` | `idac-policy` in Dev | `main` only | None, except for the release that turns security defaults off, when a reviewer is added by hand |
| `test-policy`, `prod-policy` | `idac-policy` in that tenant | `main` only | The repository owner. Administrators cannot bypass it |

One managed application trusts something else as well. `service-desk` trusts the managed identity of the sample app in its own tenant, which signs in with a token from `https://login.microsoftonline.com/<tenant ID>/v2.0`. Its file names that identity, Terraform makes the trust, and verify refuses any other.

Pull requests cannot get a token. The CI workflow has no permission to ask for one, a test fails if anyone adds it, and a pull request's branch is not `main`.

## Permission register

Everything the pipeline and its administrators hold. The same set exists in each tenant.

| Who | Holds | On | Why | Limited by |
| --- | --- | --- | --- | --- |
| `idac-read` | Graph `Application.Read.All` | The tenant's applications | Plans and verification | Read only |
| `idac-read` | Graph `Directory.Read.All` | The whole directory | Lists delegated grants, which nothing narrower can | Read only. It can also read users and groups; the pipeline prints only applications and permissions |
| `idac-read` | Graph `Synchronization.Read.All` | Every application's provisioning | Reads provisioning jobs, their mappings, and the saved settings | Read only. It cannot read the secret: Entra shows only that there is one |
| `idac-read` | Graph `Policy.Read.All` | The tenant's policies | Reads the Conditional Access policies for plans and verification, and asks What If how they apply | Read only. It can also read the tenant's other policies |
| `idac-read` | Graph `EntitlementManagement.Read.All`, from Phase 7 | Every catalog and access package | Reads the pipeline's catalog and its packages for plans and verification | Read only. Given only once the tenant records its catalog. It could read other catalogs too; the pipeline reads only its own |
| `idac-read` | Graph `AgentIdentityBlueprint.Read.All`, `AgentIdentityBlueprintPrincipal.Read.All`, and `AgentIdentity.Read.All`, from Phase 10 | Every agent blueprint, blueprint principal, and agent identity | Reads the AI agent's objects for plans, verification, and drift | Read only. Given only in a tenant with an agent |
| `idac-read` | Storage Blob Data Reader | `state-deploy`, `state-policy` | Reads deployment and policy state | Read only. Plans run without a lock |
| `idac-read` | Storage Blob Data Contributor | `evidence` | Adds plans and records | A 90-day retention policy stops it changing or deleting records. The policy is unlocked, so an administrator can remove it at teardown |
| `idac-deploy` | Graph `Application.ReadWrite.OwnedBy` | Applications and enterprise applications it owns, and new ones it creates | Creates and updates managed applications and their enterprise applications. Makes, maps, tests, starts, and pauses their provisioning jobs | Cannot touch applications it does not own, which a drill tests. Cannot add a client secret even to its own, because of the tenant's rule. Not a directory role. As an owner, it can give access to its own applications; the pipeline never does, and the [threat model](threat-model.md) records this as accepted |
| `idac-deploy` | *Access package manager*, from Phase 7 | The pipeline's catalog | Makes and changes the packages in `governance/access-packages/`: their roles, their policies, and which packages exclude each other | Only that catalog, which holds only `service-desk` and `service-desk-scim`. It is not meant to add anything to the catalog or reach another one, which Phase 7 tests. An administrator gives it by hand |
| `idac-deploy` | Storage Blob Data Contributor | `state-deploy` | Writes deployment state | Versions are kept, and deletes can be recovered for 30 days |
| `idac-deploy` | Storage Blob Data Contributor | `evidence` | Adds start and finish records | The same 90-day retention policy |
| `idac-consent` | Graph `AppRoleAssignment.ReadWrite.All` | Any enterprise application | Grants and revokes the managed applications' application permissions | **Equivalent to a Global Administrator**: it could grant anything, even to itself. Its job runs only when grants change, needs an approval in Test and Prod, checks the allowlist again, never grants to the pipeline's identities or protected objects, and records every request. None of that contains it if its job is taken over |
| `idac-consent` | Graph `DelegatedPermissionGrant.ReadWrite.All` | Delegated grants | Grants and revokes the managed applications' delegated permissions, consented for everyone | The same |
| `idac-consent` | Graph `Application.Read.All` | The tenant's applications | Finds the applications to grant to | Read only |
| `idac-consent` | Graph `AgentIdentityBlueprint.Read.All` and `AgentIdentity.Read.All`, from Phase 10 | Every agent blueprint and agent identity | Finds the AI agent's identity, to give it the test tool's role and take away anything else | Read only. Given only in a tenant with an agent |
| `idac-consent` | Storage Blob Data Contributor | `evidence` | Adds each request and Entra's answer | The same 90-day retention policy |
| `idac-policy` | Graph `Policy.ReadWrite.ConditionalAccess` | Every Conditional Access policy, and security defaults | Creates and changes the policies in `policies/conditional-access/` | **A mistake can lock everyone out of the tenant**, and it could turn security defaults off. Its environment needs an approval in Test and Prod. CI and Terraform refuse a policy that does not exclude the emergency group |
| `idac-policy` | Graph `Policy.Read.All` | The tenant's policies | Reads the policies it manages | Read only |
| `idac-policy` | Storage Blob Data Contributor | `state-policy` | Writes policy state | Versions are kept, and deletes can be recovered for 30 days |
| `idac-policy` | Storage Blob Data Reader | `state-deploy` | Looks up the IDs of the applications a policy names | Read only |
| `idac-policy` | Storage Blob Data Contributor | `evidence` | Adds records of its changes | The same 90-day retention policy |
| `idac-agent`, from Phase 10 | Graph `AgentIdentityBlueprint.Create` and `AgentIdentityBlueprintPrincipal.Create` | New agent blueprints and their principals | Makes the AI agent's blueprint and its principal, of which Entra makes it the owner, and adds the blueprint's federated credential, if this permission covers it, which Phase 10 tests | It could make other blueprints, but the plan refuses any blueprint with the agent's name that it does not own alone. It cannot delete a blueprint. Given only in a tenant with an agent |
| `idac-agent` | Graph `AgentIdentity.ReadWrite.All` | Every agent identity in the tenant | Makes the agent identity, changes its sponsor, and turns it on or off | It could change or delete any agent identity, not only the pipeline's: it is the only permission Graph lists for changing a sponsor. The pipeline never deletes one. Its job runs only when the agent changes, and needs an approval in Prod |
| `idac-agent` | Graph `AgentIdentityBlueprint.Read.All` and `AgentIdentityBlueprintPrincipal.Read.All` | Every agent blueprint and blueprint principal | Reads them again before changing anything | Read only |
| `idac-agent` | Storage Blob Data Contributor | `evidence` | Adds each request and Entra's answer | The same 90-day retention policy |
| The drift scan's issue job, from Phase 8 | GitHub `issues: write` and `actions: write` | This repository | Opens and closes one issue for each drift finding, and keeps the scan's schedule turned on | Its token lasts one run. It cannot sign in to a tenant, and runs only on `main` |
| Sample app's managed identity | Sign-in as `service-desk` | `service-desk` | Calls Graph with `service-desk`'s grants, to show what they allow | Trusted only by `service-desk`. No Azure role |
| The AI agent's identity, from Phase 10 | `Tools.Use`, given by `idac-consent` | `agent-tool`, the test tool | Calls the tool, which decides each call by its own rules | Signs in only from the `<env>-run-ai-agent` GitHub environment, with no secret. Holds no Graph permission and nothing else; a retiring agent holds nothing |
| Everyday administrator | Global Administrator | The tenant | Setup and repairs, the tenant's rule against secrets, the catalog for access packages, and preparing an application for the pipeline to take over. Never used by the pipeline | Passkey and MFA |
| Everyday administrator | Owner | The tenant's subscription | Creates the storage and grants the roles above | |
| Everyday administrator | Storage Blob Data Contributor | `state-bootstrap`, `state-deploy`, `state-policy` | Runs the setup, creates the first states, restores state | |
| Everyday administrator | Storage Blob Data Reader | `evidence` | Reads the evidence | Read only |
| Emergency accounts | Global Administrator | The tenant | Recovery if the everyday administrator is locked out | Passkey only. Two in Prod, one each in Dev and Test |
| Repository owner | Reviewer on `prod`, `test-consent`, `prod-consent`, `test-policy`, `prod-policy`, and, from Phase 10, `prod-agent` | GitHub | Approves each Prod deploy and agent change, and each grant and policy change in Test and Prod | One approval per run |

No identity holds a directory role, a client secret, or a certificate, and the tenant's rule stops anyone adding a client secret. Phase 10's `idac-agent` exists only in a tenant with an AI agent, and no tenant has one yet.

## Where to read more

- [Threat model](threat-model.md) and [decisions](decisions/)
- [Phase 0](phases/phase-0-guide.md), [Phase 1](phases/phase-1-guide.md), [Phase 2](phases/phase-2-guide.md), [Phase 3](phases/phase-3-guide.md), [Phase 4](phases/phase-4-guide.md), and [Phase 5](phases/phase-5-guide.md) guides, with every step by hand, and the [Phase 6](phases/phase-6-guide.md), [Phase 7](phases/phase-7-guide.md), [Phase 8](phases/phase-8-guide.md), [Phase 9](phases/phase-9-guide.md), and [Phase 10](phases/phase-10-guide.md) guides so far
- [Setup](../bootstrap/README.md), and the runbooks for an [interrupted release](runbooks/interrupted-release.md), [taking over an existing application](runbooks/import-an-application.md), [revoking a permission](runbooks/revoke-a-permission.md), [rotating a SAML certificate](runbooks/rotate-a-saml-certificate.md), [provisioning](runbooks/provisioning.md), and [getting back in after a Conditional Access lockout](runbooks/emergency-access.md)
