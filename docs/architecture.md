# Architecture

Applications are described in files. A merge to `main` releases them to three Entra tenants in turn: Dev, then Test, then Prod. Nothing stores a password or key. Each job signs in with a short-lived GitHub token that one identity in one tenant has been told to trust.

## How a change reaches the tenants

```mermaid
flowchart TB
  subgraph GH["GitHub repository"]
    PR["Pull request<br/>checks only, never signs in"] -->|"merge once the ci check passes"| MAIN["main"]
    MAIN -->|"every merge"| REL["Release workflow"]
  end
  REL --> DEV["Dev<br/>plan, deploy, verify"]
  DEV -->|"only if verified"| TEST["Test<br/>plan, deploy, verify"]
  TEST -->|"only if verified"| PROD["Prod<br/>plan, your approval, deploy, verify"]
```

| Step | Signs in as | Does |
| --- | --- | --- |
| Plan | `idac-read` | Works out the changes, checks them against the rules in `policies/`, and saves the plan to evidence |
| Deploy | `idac-deploy` | Runs only when there is something to change. Plans again, stops if anything differs or the plan is over 24 hours old, refuses an older commit, records its start, applies, and records its finish |
| Verify | `idac-read` | Always runs. Nothing may be left to change. Each application must exist once, have no secrets, and have only the pipeline as its owner, and so must its enterprise application, which must also require assignment. It prints each application's IDs in that tenant |

Each tenant has its own queue, so only one release runs in a tenant at a time and none is cancelled. A tenant starts only after the one before it reports `verified`. In Prod, the deploy step waits for an approval that administrators cannot bypass.

## Inside one tenant

```mermaid
flowchart LR
  subgraph GH["GitHub"]
    RJ["plan and verify jobs<br/>environment dev-read, test-read or prod-read"]
    DJ["deploy job<br/>environment dev, test or prod"]
  end
  subgraph T["Entra tenant"]
    R["idac-read"]
    W["idac-deploy"]
    APPS["Applications and their enterprise applications<br/>owned by idac-deploy"]
    ALL["All applications and enterprise applications"]
    subgraph SA["Storage account"]
      SB[("state-bootstrap")]
      SD[("state-deploy")]
      EV[("evidence<br/>unchangeable for 90 days")]
    end
  end
  RJ -->|"GitHub token"| R
  DJ -->|"GitHub token"| W
  R -->|"read"| ALL
  W -->|"create and change"| APPS
  R -->|"read"| SD
  W -->|"read and write"| SD
  R -->|"add"| EV
  W -->|"add"| EV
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

## Trust

A job asks GitHub for a token, and Entra exchanges it for one of its own only if every value below matches. There are six trusts: two identities in each of the three tenants.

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

Pull requests cannot get a token. The CI workflow has no permission to ask for one, a test fails if anyone adds it, and a pull request's branch is not `main`.

## Permission register

Everything the pipeline and its administrators hold. The same set exists in each tenant.

| Who | Holds | On | Why | Limited by |
| --- | --- | --- | --- | --- |
| `idac-read` | Graph `Application.Read.All` | The tenant's applications | Plans and verification | Read only |
| `idac-read` | Storage Blob Data Reader | `state-deploy` | Reads deployment state | Read only. Plans run without a lock |
| `idac-read` | Storage Blob Data Contributor | `evidence` | Adds plans and records | A 90-day retention policy stops it changing or deleting records. The policy is unlocked, so an administrator can remove it at teardown |
| `idac-deploy` | Graph `Application.ReadWrite.OwnedBy` | Applications and enterprise applications it owns, and new ones it creates | Creates and updates managed applications and their enterprise applications | Cannot touch applications it does not own, which a drill tests. Cannot add a client secret even to its own, because of the tenant's rule. Not a directory role. As an owner, it can give access to its own applications; the pipeline never does, and the [threat model](threat-model.md) records this as accepted |
| `idac-deploy` | Storage Blob Data Contributor | `state-deploy` | Writes deployment state | Versions are kept, and deletes can be recovered for 30 days |
| `idac-deploy` | Storage Blob Data Contributor | `evidence` | Adds start and finish records | The same 90-day retention policy |
| Everyday administrator | Global Administrator | The tenant | Setup and repairs, the tenant's rule against secrets, and preparing an application for the pipeline to take over. Never used by the pipeline | Passkey and MFA |
| Everyday administrator | Owner | The tenant's subscription | Creates the storage and grants the roles above | |
| Everyday administrator | Storage Blob Data Contributor | `state-bootstrap`, `state-deploy` | Runs the setup, creates the first state, restores state | |
| Everyday administrator | Storage Blob Data Reader | `evidence` | Reads the evidence | Read only |
| Emergency accounts | Global Administrator | The tenant | Recovery if the everyday administrator is locked out | Passkey only. Two in Prod, one each in Dev and Test |
| Repository owner | Reviewer on `prod` | GitHub | Approves each Prod deploy | One approval per run |

No identity holds a directory role, a client secret, or a certificate, and the tenant's rule stops anyone adding a client secret. Later phases add `idac-consent`, `idac-policy`, and `idac-agent`, each with its own environment and only the permissions that phase needs. The register is updated when they arrive.

## Where to read more

- [Threat model](threat-model.md) and [decisions](decisions/)
- [Phase 0](phases/phase-0-guide.md), [Phase 1](phases/phase-1-guide.md), and [Phase 2](phases/phase-2-guide.md) guides, with every step by hand
- [Setup](../bootstrap/README.md), and the runbooks for an [interrupted release](runbooks/interrupted-release.md) and for [taking over an existing application](runbooks/import-an-application.md)
