# Microsoft Entra Identity as Code — Implementation Plan

Final plan, December 10, 2026. It implements the architecture in [GitHub CI/CD Architecture for Microsoft Entra Identity Automation](github-cicd-entra-environments.md) and takes precedence wherever the two differ.

## 1. Plan at a glance

This project manages Microsoft Entra ID from files in one GitHub repository: applications, permissions, single sign-on, provisioning, Conditional Access, access packages, and AI agent identities. Every change is planned, applied, and verified in Dev, then Test, then Prod, with approval where it matters.

**Three tenants, one per environment**

| Environment | Tenant domain | Tenant ID | Used for |
| --- | --- | --- | --- |
| Dev | `dev.barndogcorp.com` | `bae113fe-c5a7-4575-8bc6-83b53fc19e4d` | First deployment of every change, and lockout and failure drills |
| Test | `test.barndogcorp.com` | `221d9498-364a-45f5-9eca-8bb5c5f517c1` | The same release as Prod, and rehearsal of tenant-wide changes |
| Prod | `barndogcorp.com` | `93981eba-ea10-4b66-a2c6-1fb824b6645f` | Simulated production, with approval before every change |

**One pipeline**

```text
Pull request    offline checks only, no access to any tenant
Merge to main   Dev -> Test -> Prod, using the same commit throughout

Inside each environment:

  plan -> deploy -> agent -> consent -> policy -> verify

  plan      read-only     works out every change and checks the guardrails
  deploy    write         applications, single sign-on, provisioning, access packages
  agent     write         AI agent identities, from Phase 10
  consent   write         permission grants
  policy    write         Conditional Access
  verify    read-only     always runs; the next environment starts only if it passes
```

Only one release can be in a tenant at a time.

**Separate identities.** Each job signs in as a different identity, split by how much damage it could do. See [Identities and approvals](#identities-and-approvals).

**Two tools.** Terraform manages the Entra objects its `azuread` provider handles well. Python covers guardrails, the gaps in the provider, and tests of real behavior. See [Terraform and Python](#terraform-and-python).

**Eleven phases, three releases**

| Phase | What you can show at the end | Days | New license |
| --- | --- | --- | --- |
| 0. Foundation | One minimal application deployed to all three tenants through the gated pipeline | 9–13 | None |
| 1. App registration | Applications created and updated from reviewed files | 3–4 | None |
| 2. Enterprise applications | Custom and gallery applications, closed until access is granted | 2–3 | None |
| 3. Graph permissions | Permission requests checked, approved, granted, and revoked; each application's own checks must pass before a release moves on | 5–7 | None |
| 4. SAML and OIDC | Real sign-in through both protocols, and a certificate rollover | 5–8 | None |
| 5. SCIM provisioning | Accounts created, updated, and disabled in a target system | 5–8 | None; provisioning must work on Free in Dev and Test |
| 6. Conditional Access | Tested policies replacing security defaults, and a recovery drill | 6–8 | P1 |
| 7. Access packages | Access requested, approved, reviewed, and expired | 5–8 | P2 |
| 8. Drift detection | Changes made outside the pipeline found and reported | 3–5 | None; in Dev and Test, the edited policy needs the licenses from Phases 6 and 7 |
| 9. Decommissioning | An application retired safely, then restored | 3–5 | None; in Dev and Test, retiring and restoring need the licenses from Phases 6 and 7 |
| 10. AI agent identity | An agent with a sponsor, narrow access, and an off switch | 5–7 | None; paid features are optional |
| **Total** | | **51–76** | |

Licenses add up. Keep the ones bought for earlier phases while their features are in use.

Release 1 is phases 0–4 (23–34 days), release 2 is phases 5–7 (16–24 days), and release 3 is phases 8–10 (11–17 days). Estimates assume one experienced engineer and include verifying each phase in all three tenants. They exclude buying licenses, the policy observation of up to two days in Phase 6, and the quarantine period in Phase 9. Re-estimate after Phase 0.

## 2. Decisions

### Settled

| Decision | Choice | Reason |
| --- | --- | --- |
| Tenants | Three existing tenants, with Prod on the root domain | One tenant per environment makes Test real evidence, and the root domain mirrors what a company would do |
| Use of the tenants | Lab use only, with synthetic data | The project replaces security defaults, applies Conditional Access to every user, and runs an identity equivalent to a Global Administrator. Keep real users, mail, and workloads out of all three. Prod already holds an earlier lab, which stays; see [Tenants and domains](#tenants-and-domains). |
| Repository | Public | On GitHub Free, Pro, and Team, required reviewers work only on public repositories. Logs, artifacts, domain names, tenant IDs, and manifests are therefore public. [GitHub environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments) |
| Reviewer | One engineer, in solo mode | No second reviewer is available yet |
| Tooling | Terraform and Python | Terraform already provides state, planning, import, and drift comparison |
| Order | Phases 0 to 10, in sequence | Each phase relies on the ones before it |

**Solo mode.** The engineer is the required reviewer, “prevent self-review” is off, and administrators cannot bypass the Prod environments. GitHub does not let authors approve their own pull requests, so `main` requires a pull request and passing checks but no approving review. Describe this as a deliberate pause, not independent review. [Pull request approvals](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/reviewing-changes-in-pull-requests/approving-a-pull-request-with-required-reviews)

**Two-person mode.** When a second person joins, turn on “prevent self-review” and require a CODEOWNERS approval on `main`. Nothing else changes.

### Needed before Phase 0

| Item | Detail |
| --- | --- |
| An Azure subscription in each tenant | Confirmed December 11, 2026. Each holds its tenant's Terraform state and, later, its test endpoints. A subscription can belong to only one tenant. [How subscriptions relate to tenants](https://learn.microsoft.com/en-us/entra/fundamentals/how-subscriptions-associated-directory) |
| Initial domains | Dev is `barndogcorpdev.onmicrosoft.com` and Test is `barndogcorptest.onmicrosoft.com`. The Prod name is deliberately kept out of this public repository. |
| Local tools | Pinned versions of Terraform, the Azure CLI, the GitHub CLI, and Python |

## 3. Design

### Tenants and domains

Each environment has its own tenant, Azure subscription, pipeline identities, GitHub environments, and Terraform state. They share only the code.

`dev` and `test` are subdomains of `barndogcorp.com`, each verified in its own tenant with a DNS TXT record. Microsoft supports verifying a subdomain in a different tenant from its root domain, but any one name can be verified in only one tenant. [Manage custom domains](https://learn.microsoft.com/en-us/entra/identity/users/domains-manage)

- **Identify tenants by tenant ID, not by domain.** CI fails if a domain and tenant ID do not belong together, or if two environments share an ID. A tenant's public OpenID configuration shows its ID, so the check needs no credentials.
- **Synthetic users sign in with the custom domain,** such as `user@test.barndogcorp.com`, so every screenshot shows its environment.
- **Emergency accounts use the `.onmicrosoft.com` domain,** so a DNS problem cannot lock out an administrator.
- **Set unique values per environment.** [Identifier URIs](https://learn.microsoft.com/en-us/graph/api/resources/application?view=graph-rest-1.0) must be unique across all of Entra ID. Redirect URIs, SAML entity IDs, and SCIM endpoints also differ.
- **Leave everything else alone.** The pipeline changes only objects it manages. Anything already in a tenant is recorded in Phase 0 and stays untouched.

**Prod already has a lab in it.** An on-premises Active Directory syncs users into the Prod tenant, and a few applications and Azure resources were there first. They stay, because a synced directory is closer to what a company has. Four rules follow:

- **The pipeline never changes them.** The IDs of existing applications, service principals, and groups are in `policies/protected-objects.json`. Users are never managed by the pipeline, so they are blocked as a type and their IDs are not published.
- **The sync is part of Prod's trust boundary.** Whoever controls the Active Directory or the sync server controls the synced accounts. No synced account may hold an admin role, approve a release, or serve as an emergency account. [Protecting against on-premises attacks](https://learn.microsoft.com/en-us/entra/architecture/protect-m365-from-on-premises-attacks)
- **The sync tool replaces its own certificate,** which lasts 90 days by default. Exempt its application from the Phase 1 certificate limits, and have the Phase 8 scan treat each replacement as expected. [How the sync signs in](https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/authenticate-application-id)
- **Dev and Test have no sync,** so they cannot show how a change affects synced users. Check at least one synced account in Prod before enforcing any Phase 6 policy.

### Identities and approvals

Split identities by how much damage each could do, not by product. A new identity is justified only when new authority would widen what an existing one can reach. (`idac` is short for identity as code.)

| Identity | GitHub environment | Added in | Does | Authority |
| --- | --- | --- | --- | --- |
| `idac-read` | `{env}-read` | Phase 0 | Plans, verification, drift | Read-only Graph permissions, added as phases need them: `Application.Read.All`, `Policy.Read.All`, `Directory.Read.All` (Phase 3), `Synchronization.Read.All` (Phase 5), `EntitlementManagement.Read.All` (Phase 7), `AuditLog.Read.All` (Phase 8) |
| `idac-deploy` | `{env}` | Phase 0 | Applications, single sign-on, SCIM, access packages | `Application.ReadWrite.OwnedBy`; `Policy.Read.All` from Phase 4; *Access package manager* on one catalog from Phase 7 |
| `idac-consent` | `{env}-consent` | Phase 3 | Grants and revocations | `AppRoleAssignment.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, `Application.Read.All` |
| `idac-policy` | `{env}-policy` | Phase 6 | Conditional Access | `Policy.Read.All`, `Policy.ReadWrite.ConditionalAccess` |
| `idac-agent` | `{env}-agent` | Phase 10 | AI agent blueprints and identities | `AgentIdentityBlueprint.Create` and `AgentIdentityBlueprint.Read.All`; `AgentIdentityBlueprintPrincipal.Create` and `AgentIdentityBlueprintPrincipal.Read.All`; `AgentIdentity.ReadWrite.All` |

That is four identities per tenant through Phase 9 and five at the end: twelve, then fifteen in total. Access packages belong to `idac-deploy` on one condition: its catalog holds only synthetic applications that identity already owns, and never groups, sites, directory roles, API permissions, or pipeline identities.

Four rules protect this split:

- **`idac-consent` is equivalent to a Global Administrator.** Microsoft warns that `AppRoleAssignment.ReadWrite.All` lets an application grant more privileges to itself, other applications, or any user. Its approval and short job reduce exposure; they do not contain it if it is compromised. [Permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference)
- **An application's owner can act as that application,** because owners can add credentials. `idac-deploy` owns the managed applications, and `idac-agent` owns the agent blueprints. Neither may own a highly privileged application. Record accountable people in the manifest, never as Entra owners. An agent's sponsor is a separate relationship and not an owner.
- **The pipeline cannot change its own identities.** An administrator creates them, their trusts, and their permissions in the bootstrap. Guardrails block any change to them.
- **Some work stays with an administrator:** catalogs, claims-mapping policies, the app management policy, security defaults, and emergency accounts. Each needs authority the pipeline should not hold.

| GitHub environment | Allowed branch | Approval |
| --- | --- | --- |
| All `{env}-read` | `main` only | None |
| All Dev environments | `main` only | None; Dev is disposable |
| `test` | `main` only | None |
| `test-consent`, `test-policy`, `test-agent` | `main` only | Required, as a rehearsal for Prod |
| All Prod write environments | `main` only | Required, with no administrator bypass |

`dev-policy` also requires approval during the Phase 6 cutover.

### Terraform and Python

Each resource type has exactly one writer.

| Writer | Responsible for | Reason |
| --- | --- | --- |
| Terraform | Applications, service principals, app roles, SAML settings and signing certificates, Conditional Access policies, named locations | The `azuread` provider covers these |
| Python | Permission grants | For delegated grants the provider asks for [`Directory.ReadWrite.All`](https://registry.terraform.io/providers/hashicorp/azuread/latest/docs/resources/service_principal_delegated_permission_grant), while Graph needs only `DelegatedPermissionGrant.ReadWrite.All`. One adapter for both grant types also keeps the allowlist check next to the write. |
| Python | SCIM jobs and mappings. The administrator's setup script saves the connection settings | The provider asks for [`Application.ReadWrite.All`](https://registry.terraform.io/providers/hashicorp/azuread/latest/docs/resources/synchronization_job), while Graph documents `Application.ReadWrite.OwnedBy`. It also keeps the connection's secret out of Terraform state. |
| Python | Access packages, their assignment policies, the application roles in them, and which packages exclude each other | The provider accepts only the group roles [`Member` and `Owner`](https://registry.terraform.io/providers/hashicorp/azuread/latest/docs/resources/access_package_resource_package_association), and lists only the broad `EntitlementManagement.ReadWrite.All`. Graph documents the catalog's narrow role for each call. (**Changed December 21, 2026:** Terraform was to manage the packages and their policies; see [Phase 7](#phase-7--identity-governance-and-access-packages).) |
| Python | AI agent objects | The provider has no Agent ID resources |
| Python | Guardrails, plan comparison, behavior tests, drift scanning, retirement checks | These are rules and process, not configuration |

Rules for Terraform:

1. **Removals must be declared.** Applications come from manifests, so deleting a file would otherwise delete the application, and `prevent_destroy` does not help once the configuration is gone. The guardrail rejects any delete or replace unless the same pull request lists it in `policies/approved-removals.json` with the environment, Terraform stack, resource address, object ID, exact action, reason, and expiry date. The expiry is checked again when the change is applied. Applications and service principals can never be removed this way, only through the retirement steps in [Phase 9](#phase-9--application-decommissioning). [Lifecycle behavior](https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle)
2. **Set owners explicitly** from the environment manifest. Do not use the provider's “current client” lookup: plans run as `idac-read`, which would then be recorded as the owner.
3. **Keep secrets out of state.** Do not use the provider's password or synchronization-secret resources.
4. **Supply credentials through environment variables.** Plan files contain the configuration, the state, and any variables passed in. [Automating Terraform](https://developer.hashicorp.com/terraform/tutorials/automation/automate-terraform)
5. **Pin the provider.** Parts of it call Graph beta endpoints internally, including the application and assignment-policy resources. Record which resources do, and test upgrades in Dev. Python adapters use Graph v1.0 unless an exception is recorded.

### Pipeline

**Sign-in.** Jobs use GitHub OIDC federation, so there is no stored deployment secret. Each identity trusts one GitHub environment. Repositories created after July 15, 2026 use a subject that includes permanent owner and repository IDs:

```text
repo:<owner>@<owner_id>/<repo>@<repo_id>:environment:<environment>
```

The published examples show this format for branches, so print the claim from a test job and register exactly what it contains. Before signing in, each job checks that the tenant and client IDs in its GitHub environment match the environment manifest. [GitHub OIDC reference](https://docs.github.com/en/actions/reference/security/oidc), [Immutable subjects in Entra](https://learn.microsoft.com/en-us/entra/workload-id/workload-identities-github-immutable-subjects)

**Pull requests.** They run formatting, schema, unit, and guardrail tests, including Terraform tests against a mock provider. They have no tenant credentials and no `id-token: write`. Never use `pull_request_target`.

**Guardrails.** The same checks run on the files in CI and again on every plan. They reject a mismatched tenant, an undeclared removal, a blocked or unlisted permission, a client secret, a change to a protected or unmanaged object, a possible duplicate, and a Conditional Access policy without the emergency exclusion.

**Promotion.** Each environment is one call to the same reusable workflow. The next one starts only when the last one reports that it was verified:

```yaml
jobs:
  dev:
    uses: ./.github/workflows/deploy-environment.yml
    with: { environment: dev }
    permissions: { contents: read, id-token: write }
    concurrency: { group: entra-dev, cancel-in-progress: false, queue: max }

  test:
    needs: dev
    if: needs.dev.outputs.verified == 'true'
    uses: ./.github/workflows/deploy-environment.yml
    with: { environment: test }
    permissions: { contents: read, id-token: write }
    concurrency: { group: entra-test, cancel-in-progress: false, queue: max }

  prod:
    needs: test
    if: needs.test.outputs.verified == 'true'
    uses: ./.github/workflows/deploy-environment.yml
    with: { environment: prod }
    permissions: { contents: read, id-token: write }
    concurrency: { group: entra-prod, cancel-in-progress: false, queue: max }
```

Every call needs its own `permissions` line. The default token is read-only, and a called workflow cannot raise its caller's permissions. Without `id-token: write`, no job can sign in.

**One release at a time per tenant.** The `concurrency` lines lock a tenant from `plan` through `verify`, including while a release waits for approval. Without that, one release's grants could land on top of another release's applications. `queue: max` matters because GitHub otherwise cancels a waiting release when another joins the queue. To let an urgent release through, reject the one that is waiting. Set this only on the calling job, not inside the reusable workflow. [Concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency), [Reusable workflow keywords](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations)

**Inside an environment.** Write jobs run only when the plan contains changes for them. GitHub skips a job when an earlier job it needs was skipped, so every write job needs an explicit condition. For example, an unchanged `consent` must not stop a changed `policy`:

```yaml
policy:
  needs: [plan, deploy, agent, consent]
  if: >-
    !cancelled() && needs.plan.outputs.policy_changes == 'true' &&
    !contains(needs.*.result, 'failure') && !contains(needs.*.result, 'cancelled')
```

`verify` uses `if: always()`. It passes only if `plan` succeeded and each write job either succeeded, or was skipped and the plan shows no changes for it. A failed, cancelled, or skipped verification, or from Phase 3 a failed application check, leaves `verified` empty and stops the release.

**From plan to change**

1. `plan` runs as `idac-read`. It works out the Terraform and Python changes, applies the guardrails, stores the full plans privately, prints a sanitized summary, and outputs a digest of each write job's changes and the time the plan was made. The summary lists each resource, the action, and which fields change. Changes refer to objects by logical key, so a grant can be planned for an application that does not exist yet.
2. Where approval is required, the reviewer reads the plan and confirms the manual checks it lists, such as sign-in tests in Test. The approval comment links the evidence.
3. The write job refuses a stale release. It reads every commit that has started changing this tenant, including failed attempts, and stops unless each one is this commit or an ancestor of it. Then it records its own start.
4. It rejects the plan from step 1 if that plan is more than 24 hours old. Then it saves a fresh plan to a file, compares its changes with the digest from step 1, and applies that exact file only if they match. Otherwise it stops and needs a new plan and approval.
5. `verify` runs as `idac-read`. A second plan must show no changes, and the automated behavior tests must pass. An empty plan alone is not proof that sign-in, access, or provisioning works.
6. From Phase 3, each application's own checks run from outside the tenant, in a job that cannot sign in. The tenant counts as verified only when they pass too. See [per-application checks](#phase-3--microsoft-graph-permission-configuration).

**Rollback.** Revert the commit and let the revert go through the same pipeline. The one exception is a retired application, which cannot come back by a revert; see [Phase 9](#phase-9--application-decommissioning). In an emergency an administrator fixes the tenant by hand, then the repository is corrected to match. Changes across Entra objects are not a transaction, so a failed run can leave part of a change in place; the next plan shows what remains.

**Public logs.** Send Terraform and adapter output to a file and print only the sanitized summary. Never turn on debug logging. Redact tokens, credentials, personal data, and vendor responses.

### State and evidence

Each tenant has one storage account in its own subscription. Pipeline identities reach it with the same federated sign-in they use for Graph, so no separate storage identities are needed. [Azure state backend](https://developer.hashicorp.com/terraform/language/backend/azurerm)

| Container | Written by | Read by |
| --- | --- | --- |
| `state-bootstrap` | Administrator | Administrator |
| `state-deploy` | `idac-deploy`; the administrator, to create the first empty file and for repairs | `idac-read`; `idac-policy`, to look up application IDs |
| `state-policy` | `idac-policy` | `idac-read` |
| `evidence` | All pipeline identities | All pipeline identities and the reviewer |

State containers use versioning and soft delete, with a tested restore. The `evidence` container holds full plans, deployment records, and adapter journals. A container-level retention policy, which only an administrator can change, lets records be added but not altered or deleted until they expire. Every file name includes the run, attempt, job, and step, so no identity ever needs to overwrite one. [Container-level retention](https://learn.microsoft.com/en-us/azure/storage/blobs/immutable-container-level-worm-policies)

### Demonstration applications

One small sample web app carries most of the story. It needs two applications in Entra, because Microsoft does not support provisioning for an ordinary app registration and recommends a second, non-gallery application for it. [Provisioning limits](https://learn.microsoft.com/en-us/entra/identity/app-provisioning/known-issues)

| Application | What it is | Created from | Used in |
| --- | --- | --- | --- |
| `service-desk` | Sign-in for the sample web app: OIDC, two roles, and one Graph permission | An app registration | Phases 0–4, 7, and 9 |
| `service-desk-scim` | Provisioning into the same web app | The non-gallery template | Phases 2, 5, 7, and 9 |
| `saml-demo` | SAML sign-in to a small page in the sample web app. Made from the Microsoft Entra SAML Toolkit's template, whose website was stopped | The application gallery | Phases 2 and 4 |
| `ai-agent` | A small agent with one test tool | An Agent ID blueprint | Phase 10 |

Host the sample app and the agent in each tenant's own subscription, for example on Azure Container Apps, which has a free monthly allowance. Deploy them with a simple script; they are test fixtures, not part of this pipeline.

They sign in through a user-assigned managed identity that their Entra application trusts, so they need no client secret. This works only when both are in the same tenant, which is another reason for one subscription per tenant. [Managed identity as a credential](https://learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity)

### Repository layout

```text
.github/workflows/       ci.yml, release.yml, deploy-environment.yml, drift.yml
bootstrap/               run by an administrator: storage, identities, trusts,
                         groups, catalogs, claims policies, GitHub environments
environments/            dev.json, test.json, prod.json
applications/            service-desk.json, service-desk-scim.json,
                         saml-demo.json, ai-agent.json
policies/                permission-allowlist.json, approved-removals.json,
                         protected-objects.json, conditional-access/
governance/              access-packages/
schemas/                 one schema for each kind of manifest
terraform/modules/       application, enterprise-app, conditional-access
terraform/stacks/        deploy/, policy/
src/entra_iac/           Graph client, guardrails, plan comparison, adapters, scanner
samples/                 service-desk/, agent/
tests/                   unit/, guardrail/, integration/, security/
docs/                    decisions/, phases/, threat-model.md, runbooks/, demo-guide.md
```

Manifests are the single source of what should exist. Terraform and Python read the same files. An environment manifest looks like this:

```json
{
  "environment": "test",
  "tenantId": "221d9498-364a-45f5-9eca-8bb5c5f517c1",
  "customDomain": "test.barndogcorp.com",
  "initialDomain": "barndogcorptest.onmicrosoft.com",
  "deployObjectId": "<service principal object ID of idac-deploy>",
  "clientIds": {
    "read": "<client ID of idac-read>",
    "deploy": "<client ID of idac-deploy>"
  }
}
```

Later phases add the other client IDs. The Prod manifest leaves out `initialDomain`. An application manifest starts small, and each phase adds what it needs:

```json
{
  "key": "service-desk",
  "purpose": "Sample service desk web app",
  "businessOwner": "it-operations",
  "technicalOwner": "identity-team",
  "lifecycle": "active",
  "createdFrom": "registration",
  "signOn": { "mode": "oidc" },
  "roles": ["Agent", "Administrator"],
  "graphPermissions": [
    {
      "value": "User.Read.All",
      "type": "application",
      "justification": "Look up the requester",
      "reviewBy": "2027-06-30"
    }
  ],
  "environments": {
    "dev": { "redirectUris": ["https://<dev address>/signin-oidc"] },
    "test": { "redirectUris": ["https://<test address>/signin-oidc"] },
    "prod": { "redirectUris": ["https://<prod address>/signin-oidc"] }
  }
}
```

The logical `key` is stable across tenants; object IDs are not. Display names are not unique, so never use them to identify an object. Keep application object ID, application client ID, and service principal object ID as separate fields everywhere.

## 4. Phases

Work through the phases in order. Two different tests apply:

- **A release is promoted** when `verify` and, from Phase 3, every application's own checks pass, and any required approval is given.
- **A phase is accepted** when its “Done when” list is met in all three tenants. Fault-injection and lockout drills stay in Dev, and their evidence is reviewed before Prod.

**Before leaving any phase,** two more things must be finished, in this order:

1. **A guide to the phase,** in `docs/phases/`. It lists everything that was built and gives step-by-step instructions for doing each part by hand, so the work can be reviewed or rebuilt without the scripts.
2. **A review by Codex** of the phase's work, including the guide. Its findings are fixed, and it signs off.

The next phase does not start until both are done.

**Working ahead, decided December 21, 2026.** Code for a later phase may be written and merged before the phase in front of it closes, as long as merging it changes no tenant. The P2 trials in Dev and Test last 30 days, so their days go to tenant work rather than writing code.

- **Until its phase starts, that code stays switched off.** No schedule, no scan after each release, no alert for a missing scan, and no read that needs a permission or setup that is not there yet.
- **The jobs that deploy today's changes never read a later phase's files.**
- **Tenant work and each phase's close stay in order.** A phase's tenant work starts only when the phase before it has its guide and Codex's sign-off. The one exception is the one in Phase 6: Phase 7's work may begin in Dev during Prod's observation.

### Phase 0 — Foundation and first working path

**Result:** one minimal application, the first version of `service-desk`, reaches all three tenants through the full pipeline. Build this as a thin path through every stage before adding depth, because the controls cannot be tested without something real to deploy.

**Build: tenants and accounts**

- **Done December 11, 2026:** each tenant is a workforce tenant with its own active Azure subscription, its custom domain is verified and primary, and no other tenant governs it. Repeat these checks if a tenant is ever replaced, because external tenants do not support the features phases 5 and 7 need. [Feature comparison](https://learn.microsoft.com/en-us/entra/external-id/customers/concept-supported-features-customers)
- **Done December 11, 2026:** record what already exists in each tenant and put it on the protected list. Dev and Test are empty apart from their administrators. Prod has the synced users, the sync application, and other applications.
- Set up four emergency access accounts: two in Prod, and one each in Dev and Test. Microsoft recommends at least two per tenant; having one in Dev and Test is an accepted lab exception. Give them passkeys (FIDO2) that differ from the daily administrator's sign-in method. Passkeys also satisfy Microsoft's mandatory MFA requirement. [Emergency access guidance](https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/security-emergency-access) **Done December 11, 2026:** the engineer signed in to all four with a passkey.
- Turn on MFA, a transfer lock, and automatic renewal for the domain registrar and DNS accounts. Whoever controls that DNS zone can redirect any sign-in or test endpoint hosted under it, and can claim the domain elsewhere if it is ever removed from these tenants. **Done December 11, 2026:** one account covers both the registrar and DNS, and all three settings are on.
- Protect the GitHub account just as carefully. In solo mode it controls all three tenants. **Done:** two-factor authentication is on.

**Build: repository**

- Add the layout, schemas, lock files, CODEOWNERS, architecture decisions, and a short threat model covering workflow compromise, privilege escalation, changes crossing environments, and administrator lockout. **Done December 11, 2026.**
- Block force pushes to `main`, and protect it with one required check that uses `if: always()` and fails unless every other CI job passed. Requiring the jobs directly is not enough, because a job skipped by a condition counts as a success. Avoid path filters on that workflow, because they leave the check pending. [Required checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks) **Done December 11, 2026.**
- Require approval for workflow runs from all external contributors. Allow only selected actions, pinned to commit SHAs. Make the default token read-only. Turn on secret scanning with push protection. [Actions settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository) **Done December 11, 2026.**

**Build: bootstrap and pipeline**

- Write a bootstrap that an administrator runs once per tenant. A small script creates the storage; Terraform then creates `idac-read`, `idac-deploy`, and their trusts and permissions; a last step creates the GitHub environments. The emergency exclusion and pilot groups wait for Phase 6, because protecting a group from ordinary group administrators needs P1 and must be chosen when the group is created. Get Dev working first, then run it unchanged for Test and Prod. **Done December 11, 2026:** the GitHub step also turns off administrator bypass, which GitHub allows by default.
- Build the reusable workflow, guardrails, plan comparison, sanitized summary, tenant lock, and stale-release check. **Done December 11, 2026.**
- Build the Python Graph client with paging, bounded polling, `Retry-After` handling, and redaction. After an unclear timeout it looks for the object before trying to create it again. **Done December 11, 2026:** paging, `Retry-After` handling, and sanitized output; verify looks again for about a minute when a new application is not visible yet. Terraform, not Python, creates objects in Phase 0, so Terraform's duplicate refusal and the [interrupted release runbook](docs/runbooks/interrupted-release.md) cover the timeout case.
- Deploy the first version of `service-desk`: one app registration, with nothing else attached. **Done December 11, 2026,** in all three tenants.

**Done when**

- One commit reaches Dev, Test, and Prod. A second run finds no changes, skips the write jobs, and still passes. (Passed December 11, 2026.)
- The same bootstrap set up all three tenants, with differences only in the environment manifests. (Passed December 11, 2026.)
- Sign-in works with no stored secret. A job using the wrong repository, branch, environment, or tenant is refused, and pull requests cannot get a token. (Passed December 11, 2026. The wrong repository is ruled out by the trust settings, which name this repository by its permanent ID, rather than by a live attempt.)
- The Prod write job cannot start before approval. (Passed December 11, 2026.)
- These are all rejected: a plan that changed after approval, a plan older than 24 hours, a stale release, and an undeclared delete or replace. (Passed December 11, 2026.)
- A failed, cancelled, or skipped verification in Dev or Test stops the release. (Passed December 11, 2026, with a failed verification in Dev.)
- Three releases queued for one tenant all run in order, one at a time, and none is cancelled, even while one waits for approval. (Passed in Dev on December 11, 2026, with nothing waiting for approval. The approval case moves to Phase 1, whose first approved edit is a real change to Prod.)
- `idac-read` cannot change state or any tenant object, and no pipeline identity can alter or delete an existing evidence record. (Passed December 11, 2026.)
- An interrupted run is completed without creating a duplicate, and an earlier state version is restored on a fresh runner. (Passed December 11, 2026. In Dev, `service-desk` was removed from state, the next release refused, and the runbook's pull request took over the same object.)
- An emergency account has signed in to each tenant, and the tests are recorded. (Passed December 11, 2026.)
- Public logs contain nothing beyond the sanitized summaries. (Passed December 11, 2026.)
- The [Phase 0 guide](docs/phases/phase-0-guide.md) is complete, and Codex has reviewed everything built in this phase and signed off. (Signed off December 11, 2026, after two rounds. Its eight findings, and a CI defect found while fixing one of them, were fixed.)

**Evidence:** architecture and trust diagrams, threat model, permission register, one full release run, and a recorded approval. The diagrams and register are in [Architecture](docs/architecture.md).

### Phase 1 — Automated application registration

**Build:** grow `service-desk` into a full manifest and module, with import of existing applications. Start with single-tenant applications, validated redirect URIs, and no passwords. Write the logical key into the application's notes, and set `prevent_duplicate_names`. **Done December 12, 2026:** the module manages the name, note, description, owner, account type, and each tenant's redirect addresses. CI refuses `graphPermissions`, `roles`, and `signOn` until Phase 3 or 4 applies them, so a manifest never promises what the tenant will not have.

Adopting an application that `idac-deploy` does not own is an administrator action. The identity must own both the application and its service principal. [Create application](https://learn.microsoft.com/en-us/graph/api/application-post-applications?view=graph-rest-1.0), [Update application](https://learn.microsoft.com/en-us/graph/api/application-update?view=graph-rest-1.0) **Done December 12, 2026:** the [runbook](docs/runbooks/import-an-application.md) gives the administrator's steps. Signed in as `idac-read`, the plan refuses an application made on or before December 10, 2026, which the tenant's rule against secrets does not cover. It also refuses one with a secret, a certificate, or an outside trust, or whose service principal has another owner or a credential. The administrator confirms that neither has an app management policy of its own.

**Duplicate check.** Before any create, the guardrail searches the tenant for an unmanaged object with the same logical key. If it finds one, the run stops until that object is imported or removed. This applies to every resource type in later phases, because most Entra objects allow duplicate names. **Done in Phase 0** for applications.

**Tenant guardrail.** An administrator configures the app management policy in each tenant to block new client secrets and limit certificate lifetimes. Entra then enforces the rule even if CI is bypassed. Its restrictions cover passwords, keys, and identifier URIs but not federated credentials, so the ownership rules still matter. Test it against the Phase 4 signing certificates and exempt individual applications where necessary, including Prod's sync application. [App management policies](https://learn.microsoft.com/en-us/graph/api/resources/applicationauthenticationmethodpolicy?view=graph-rest-1.0) **Done December 12, 2026,** in all three tenants, with `entra-iac bootstrap <env> app-policy`. New client secrets are blocked and certificates are limited to 365 days, for applications and service principals made after December 10, 2026. That covers everything the pipeline owns. Prod's earlier applications, including the sync application, were made on December 1 and fall outside the rule, so no exemption was needed. Any change to the policy makes Entra record Microsoft's own identifier URI rule as set by the administrator; its settings did not change.

**Done when**

- A manifest creates exactly one application, a second run changes nothing, and an approved edit changes only the managed fields. (Passed December 12, 2026. Phase 0 created `service-desk` once in each tenant, and every verification checks there is exactly one. The approved edit added one redirect address in each tenant. Snapshots before and after differ only in the redirect addresses, and the next two releases found nothing to change.)
- While the first approved edit waits for approval in Prod, two more releases are queued. All three run in order, one at a time, and none is cancelled. (Carried over from Phase 0. Passed December 12, 2026: releases 48990506074 and 48990517334 waited at Prod behind 48990107176 until it was approved, then ran in turn, and none was cancelled.)
- Bad redirect URIs, conflicting logical keys, and wrong tenant mappings fail in CI. (Passed December 12, 2026. Each rule has a test that breaks it on purpose, in the required `ci` check.)
- `idac-deploy` cannot modify an application it does not own, or add credentials to a privileged one. (Passed December 12, 2026, in Dev. Entra refused every attempt on `idac-read` and on `idac-deploy` itself, and the plan refused to adopt an application `idac-deploy` does not own.)
- Entra itself refuses a new client secret. (Passed December 12, 2026: for `idac-deploy` in Dev, and for an administrator in Test and Prod, with `CredentialTypeNotAllowedAsPerAppPolicy`.)
- The [Phase 1 guide](docs/phases/phase-1-guide.md) is complete, and Codex has reviewed everything built in this phase and signed off. (Signed off December 12, 2026, after two rounds. Its five findings were fixed, including one blocker: taking over an application older than the tenant's rule.)

**Evidence:** a reviewed manifest, sanitized plan, the resulting registration, and the refused attempts.

### Phase 2 — Enterprise application creation

**Build:** the service principal for `service-desk`, and a module for applications created from a template: `saml-demo` from the gallery, and `service-desk-scim` from the non-gallery template (`8adf8e6e-67b2-4cf2-a259-e3dc5476c621`). The registration defines an application; the enterprise application is its service principal in one tenant. Require assignment by default, so new applications are closed until access is granted. [Create service principal](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-serviceprincipals?view=graph-rest-1.0) **Done December 12, 2026,** in all three tenants. Each enterprise application is owned by `idac-deploy` alone, requires assignment, and is listed under **Enterprise applications**. A drill showed first that `idac-deploy` owns what it makes, so it needed no new permission. It also showed that an owner can give access to its own application; that is accepted in the [threat model](docs/threat-model.md).

For template applications, use `azuread_application` with `template_id`, plus `azuread_service_principal` with `use_existing`. One call creates the pair, so never create either half separately. [Instantiate template](https://learn.microsoft.com/en-us/graph/api/applicationtemplate-instantiate?view=graph-rest-1.0) As it takes the pair over, the provider writes the application's home page, sign-in addresses, and token version, and the enterprise application's tags. So give it each template's own values, recorded in a file that a drill compares with what Entra makes. **Done December 12, 2026,** after a repair: the first release cleared those settings, and release 49019569511 restored them in all three tenants. The [Phase 2 guide](docs/phases/phase-2-guide.md#6-problems-found-and-how-they-were-fixed) explains it.

**Interrupted creation.** The provider first names a template application `TERRAFORM_INSTANTIATE_<uuid>` and renames it afterwards, so a search by name misses an orphan. The duplicate check also looks for that prefix. The prefix is only a clue: the run stops until an administrator identifies the pair and either imports it or removes it. **Done December 12, 2026:** the [runbook](docs/runbooks/interrupted-release.md#a-half-made-application-from-a-template) gives the administrator's steps.

**Test users.** Until Phase 7, an administrator assigns the few synthetic users by hand. Do not use `idac-consent` for routine assignments.

**Done when**

- Each application has exactly one service principal in each tenant, with the right owner and assignment required. (Passed December 12, 2026. Every verification since release 49013263792 checks this in each tenant, and that each one is listed under **Enterprise applications**.)
- A second run creates nothing new. (Passed December 12, 2026: release 49020654193, run after the repair, found nothing to change in any tenant.)
- A run interrupted before the final name is written leads to one application, not two. (Passed December 12, 2026, in Dev. A drill left a pair under the temporary name, and the plan refused to make another until it was removed, in runs 49013726899 and 49020411844.)
- The [Phase 2 guide](docs/phases/phase-2-guide.md) is complete, and Codex has reviewed everything built in this phase and signed off. (Signed off December 12, 2026, after three rounds. Its five findings were fixed; none was a blocker. The largest: the enterprise drill passed even when it could not delete what it made, and the runbook had no recovery for an enterprise application that a run made but did not record.)

**Evidence:** a diagram of applications and service principals, and an inventory showing different Dev, Test, and Prod IDs for the same logical application. (Both in place: the diagram is in the [architecture](docs/architecture.md#applications-in-each-tenant), and the inventory in the [Phase 2 guide](docs/phases/phase-2-guide.md#5-the-applications-in-each-tenant).)

### Phase 3 — Microsoft Graph permission configuration

**Build:** `idac-consent`, a permission allowlist, and a Python adapter for grants. Every request records the API, permission, type, justification, and review date. Start the sample web app here as a small service that calls Graph as `service-desk` and reports whether it was allowed. From this phase `idac-read` also needs `Directory.Read.All`, the least privilege that can list delegated grants. [List delegated grants](https://learn.microsoft.com/en-us/graph/api/oauth2permissiongrant-list?view=graph-rest-1.0) **Done December 13, 2026,** in all three tenants. `service-desk` asks for and is granted `User.Read.All` (application) and `User.Read` (delegated). The sample app runs on Azure Container Apps, because each subscription allows no free App Service plan.

Treat these as three separate things: permissions an application asks for (`requiredResourceAccess`), application permissions it has been granted (app role assignments), and delegated permissions it has been granted (`oauth2PermissionGrants`). Removing a permission from a manifest proposes a revocation; only reading the grant back proves it. [Application grants](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-approleassignedto?view=graph-rest-1.0), [Delegated grants](https://learn.microsoft.com/en-us/graph/api/oauth2permissiongrant-post?view=graph-rest-1.0)

| Tier | Examples | Rule |
| --- | --- | --- |
| Blocked | `RoleManagement.ReadWrite.Directory`, `AppRoleAssignment.ReadWrite.All`, `Application.ReadWrite.All`, `Directory.ReadWrite.All` | The pipeline never grants these |
| Sensitive | `User.Read.All`, `Mail.Read`, `Group.ReadWrite.All` | Justification and review date required; approved on the consent job in Test and Prod |
| Standard | `User.Read`, `openid`, `profile` | Normal pull request checks |
| Not listed | Anything else | Blocked until someone classifies it |

The allowlist is enforced by code that `idac-consent` itself runs, so it does not stop a compromised job. Phase 8 therefore reports any grant that has no matching approval.

**Try a narrower identity.** A custom directory role tied to an app consent policy could replace `AppRoleAssignment.ReadWrite.All`. Microsoft documents this for application permissions in general, but not whether it covers Microsoft Graph app roles or works for a service principal. It needs P1, so test it in Phase 6. [Custom consent roles](https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/custom-consent-permissions)

**Per-application checks.** An application's file can list its own check scripts, kept in `checks/<key>/`. They must pass in each tenant before the release moves on:

- **Where they run:** after `verify`, in their own job, which has no permission to sign in to any tenant. A script reaches the application only from outside, as a browser would, and can neither read the directory nor change anything in Entra. A check that needs to read Entra belongs in `verify`, which sanitizes what it prints.
- **Pass or fail:** a script passes by exiting with 0 within a fixed time limit. It is given the tenant's name and the application's object ID, client ID, and enterprise application ID, and uses only Python's standard library. CI refuses a listed script that is missing or outside the application's own folder.
- **What a failure stops:** the tenant counts as verified only when `verify` and every check pass, so a failing check stops the release before the next tenant. The change stays in the tenant where the check failed. A release moves every application together, so one failing check holds up every other change until the application or its check is fixed. In Prod, the last stop, a failing check can only report the problem.
- **Logs:** only each script's result and a one-line reason, cut to a fixed length, reach the log, because the logs are public.
- **Reach:** the application must be reachable from GitHub's runners.

The sample web app's checks are the first: it must be allowed what it was granted and refused everything else.

**Done when**

- An application is refused a protected operation before consent, succeeds after approved consent, and is still refused anything it was not granted. (Passed December 13, 2026, in run 49129727301: refused in Test and Prod before their grants, then allowed to read users and still refused groups in all three tenants.)
- A request for a blocked or unlisted permission fails in CI, and the consent job also refuses it if CI is bypassed. (Passed: CI's tests, and the consent drill in run 49130920490.)
- A revoked grant is gone when read back, and a call made with a new token is refused. Judge this by the call, not by decoding the token. Tokens already issued can keep working until they expire. (Passed December 13, 2026, in run 49132834376: a grant made by hand was revoked in all three tenants, read back as gone, and the sample app's next call was refused.)
- A failed read of any grant makes the plan incomplete and stops the release. (Passed: unit tests, and the deploy drill in run 49130920490.)
- An application's failing check stops the release before the next tenant, and the job that runs the checks cannot sign in to any tenant. (Passed December 13, 2026, in run 49132604942: Dev's check failed on purpose, and Test and Prod were skipped. The job held only read access to the repository.)
- The [Phase 3 guide](docs/phases/phase-3-guide.md) is complete, and Codex has reviewed everything built in this phase and signed off. (Signed off December 13, 2026, after three rounds. Its eight findings were fixed; none was a blocker. The largest: an approval named each grant's key but not the objects it went to, so it now covers both, and grants go only to objects `idac-deploy` alone owns.)

**Evidence:** a permission request, the approval, the resulting grants, allowed and refused API calls, a release stopped by a failing check, and a revocation runbook. All are in the [Phase 3 guide](docs/phases/phase-3-guide.md) and the [revocation runbook](docs/runbooks/revoke-a-permission.md).

### Phase 4 — SAML and OIDC configuration

**Build:** one working application for each protocol.

- **OIDC:** add sign-in to the sample web app, using authorization code flow with PKCE and a supported library. Configure redirects, single-tenant authority, logout, claims, and roles. The application checks issuer, audience, nonce, state, and authorization. [Authorization code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow)
- **SAML:** `saml-demo`, the Microsoft Entra SAML Toolkit. Configure entity ID, reply URL, claims, and signing certificate, and document the vendor-side steps. **Changed December 14, 2026:** the toolkit's website was stopped, so `saml-demo` signs in to a small SAML page in the sample web app instead. The page checks Entra's signature against the certificates it trusts, which an administrator sets from `saml-demo`'s own. [SAML configuration](https://learn.microsoft.com/en-us/graph/application-saml-sso-configure-api), [SAML Toolkit](https://learn.microsoft.com/en-us/entra/identity/saas-apps/saml-toolkit-tutorial)

**Certificate rollover.** Add a second certificate, confirm the application trusts it, switch the active certificate, test sign-in, and only then remove the old one through a declared removal. Never replace the only active certificate in one step. Warn at 60, 30, and 7 days before expiry.

**Claims policies.** Creating one needs `Policy.ReadWrite.ApplicationConfiguration`, which can also change the Phase 1 app management policy. An administrator therefore creates claims policies in the bootstrap, and `idac-deploy` only assigns them. Graph documents `Application.ReadWrite.OwnedBy` with `Policy.Read.All` for that. The Terraform provider asks for more, so prove the narrower permissions or assign the policy with Python. **Not built in Phase 4:** Entra's standard claims and the applications' roles cover every test, so the engineer decided on December 13, 2026, to leave claims policies until something needs one. [Create claims policy](https://learn.microsoft.com/en-us/graph/api/claimsmappingpolicy-post-claimsmappingpolicies?view=graph-rest-1.0), [Assign claims policy](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-claimsmappingpolicies?view=graph-rest-1.0), [Update app management policy](https://learn.microsoft.com/en-us/graph/api/tenantappmanagementpolicy-update?view=graph-rest-1.0)

**Done when**

- Assigned users sign in through both protocols with the expected claims and roles, and unassigned users are refused. (Passed December 15, 2026, by hand in all three tenants: the test user given access signed in with OIDC, with the `Agent` role, and with SAML, and the one without was refused by both applications with `AADSTS50105`.)
- A wrong redirect, issuer, audience, or role is refused. (Passed: the test user was refused the `Administrator` page in all three tenants. `service-desk`'s check proves after every release that Entra answers no address nobody registered, and Entra refused a SAML request with an unregistered reply address in Dev, with `AADSTS50011`. The sample app's and the SAML page's tests forge a wrong issuer, audience, tenant and address. Entra refused a Dev account at Prod's page.)
- A certificate rollover completes without a failed sign-in, and the recovery steps are tested. (Passed December 15, 2026: `saml-demo` moved from certificate `2026-12` to `2026-12-b` in all three tenants through three pull requests, with sign-in tested after the switch. Switching back by hand, and the next release switching forward again, were tested in Dev.)
- The [Phase 4 guide](docs/phases/phase-4-guide.md) is complete, and Codex has reviewed everything built in this phase and signed off. (Signed off December 15, 2026, after two rounds. Its five findings were fixed; none was a blocker. The largest: verify accepted a SAML certificate that had lost its signing key or password, which Entra could not sign with, so it now requires all three of each certificate's credentials.)

Interactive sign-in stays a recorded manual check, because automating it would mean weakening MFA.

**Evidence:** sequence diagrams, sanitized sign-in traces, pass and fail results, and a rollover runbook. All are in the [Phase 4 guide](docs/phases/phase-4-guide.md) and the [rollover runbook](docs/runbooks/rotate-a-saml-certificate.md).

### Phase 5 — SCIM provisioning configuration

**No new licenses are bought for this phase.** **Changed December 15, 2026:** the plan first started licenses here. Microsoft lists automated user provisioning to SaaS applications in Free, but the documentation reviewed does not confirm that for a custom SCIM endpoint. So before building, create a temporary non-gallery application and provisioning job in Dev, see what Entra allows, and delete both. (Done December 15, 2026: Entra created, configured, started, and paused the job on Free without a license refusal. It also answered a request for provisioning logs, so look there again once users flow.) That is only a first check: this phase is accepted when users are provisioned end to end in Dev and Test on Free. If licensing prevents that, the phase stays open, and any change to licenses is a separate decision. [Entra licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing)

Provisioning logs do need P1 or P2. Prod has them through the P2 licenses it already holds. Dev and Test are diagnosed with the job's status, the result of provisioning one user on demand, and the endpoint's own records. Groups are not provisioned: that needs P1, and nothing here uses them.

**Build:** a small SCIM 2.0 endpoint in the sample web app, and a Python adapter for `service-desk-scim`.

- **The endpoint** creates, finds, reads, updates, disables, and deletes users, and never holds two accounts for one person. The sample app scales to zero, and what it holds in memory goes with it, so the accounts are kept in Azure Table Storage. The administrator's sample app setup makes a small storage account for it in the app's own resource group, apart from the account that holds the pipeline's state, with shared keys turned off. It gives the app's managed identity `Storage Table Data Contributor` on that table alone. [Table roles](https://learn.microsoft.com/en-us/azure/storage/tables/assign-azure-role-data-access)
- **The adapter** finds the provisioning template, creates the job without starting it, sets the mappings, checks that the saved settings limit the scope to assigned users and turn on accidental-deletion protection, tests the connection, and only then starts the job for a few synthetic users. The adapter has to enforce this itself: in the Dev check, Entra started a job whose connection test had just failed, and the template provisions groups unless they are turned off. The guardrails refuse a file that widens the scope or turns the protection off. [Create job](https://learn.microsoft.com/en-us/graph/api/synchronization-synchronization-post-jobs?view=graph-rest-1.0), [Start job](https://learn.microsoft.com/en-us/graph/api/synchronization-synchronizationjob-start?view=graph-rest-1.0), [Set connection settings](https://learn.microsoft.com/en-us/graph/api/synchronization-serviceprincipal-put-synchronization?view=graph-rest-1.0)

Each environment has its own endpoint, data, and secret, so a Dev run cannot change Prod accounts.

**Entra connects with a client identifier and a secret that only Entra holds.** **Changed December 16, 2026:** the plan first kept one long-lived token per tenant as a GitHub environment secret, and then, on December 15, chose workload identity federation, which stores no secret. Microsoft's guide says federation is supported for non-gallery applications, but in Dev neither the admin center nor Graph offers it for one. OAuth2 client credentials is the stronger of the two methods Entra does offer, because the secret is sent only to get a token that lasts an hour. Leaving the bearer token blank needs no secret, but Microsoft says that is for testing only. [SCIM authentication](https://learn.microsoft.com/en-us/entra/identity/app-provisioning/use-scim-to-provision-users-and-groups)

- **The secret.** `entra-iac bootstrap <env> provisioning` makes 256 random bits for each tenant, tests them with the app and with Entra, and only then saves them in Entra, which never shows them again. The app holds only a hash. The secret is never printed, written to a file, or kept in GitHub, the repository, or Terraform state. Running the command again with `--new-secret` replaces it.
- **What the app accepts.** Only the `client_credentials` grant, for the one client identifier and secret its settings name.
- **What the app issues.** A random token that lasts an hour at most, works only on this tenant's SCIM endpoint, and opens no sign-in page. Table Storage keeps its hash and expiry, so it outlives a restart and can be revoked. There are no refresh tokens, and no token is ever logged.
- **One save replaces every setting.** Graph drops any provisioning setting that a save leaves out, including the secret. So the setup script saves the scope and the deletion limit together with the secret, and the pipeline only checks them. Changing either one means running the script again, with a new secret.

If Microsoft later offers federation for these applications, only the app's check and the setup script change.

**Done when**

- Creating, updating, removing, and re-adding a user each reach the target system without creating duplicates, and out-of-scope users never appear. (Passed December 18, 2026 in Dev, on the job's scheduled cycles, with the same account throughout; and December 19 in Test, where the first cycle created the account. The user never given access appeared in neither app.)
- A broken connection stops the job before it starts. (Passed December 19, 2026 in Dev: with only the app's side broken, the release stopped at the connection test, and the job stayed paused. A spike in deletions tripping the protection was dropped on December 19, 2026, and listed in [Tests to consider for later releases](docs/future-tests.md). The limit stays set, and every plan checks it.)
- The app gives no token for a wrong client identifier, a wrong secret, or the hash it holds. One tenant's secret does not work in another. (Passed December 19, 2026: all three refused in Dev, and the hashes held by Dev's and Test's apps differ.)
- The SCIM endpoint accepts one kind of credential only: an unexpired token the app issued in that tenant. The secret itself opens nothing. (Passed in Dev: the secret as a bearer token, no token, and a made-up one were refused. A token's expiry after an hour is proven by the app's tests.)
- Accounts, their disabled state, and a valid token survive a restart of the app. (Passed December 19, 2026 in Dev.)
- Results are checked in the target system. A successful Graph call is not enough. (Every result was read from the app.)
- A replaced secret and a paused job are both recovered. Replacing the secret, or turning the connection off in the app, refuses at once every token already issued. (Passed December 19, 2026 in Dev, in two drills.)
- The [Phase 5 guide](docs/phases/phase-5-guide.md) is complete, and Codex has reviewed everything built in this phase and signed off. (Signed off December 19, 2026, after two rounds. Its three findings were fixed; none was a blocker. The largest: the guide's by-hand steps did not move an older sample app to the image with this sign-in, or give `idac-read` its new permission.)

**Evidence:** attribute mapping, lifecycle results, target account state, and an operations runbook. All are in the [Phase 5 guide](docs/phases/phase-5-guide.md) and the [provisioning runbook](docs/runbooks/provisioning.md).

### Phase 6 — Conditional Access policies

A mistake here can lock everyone out of a tenant. New tenants start with security defaults on, and those must be turned off before Conditional Access policies can be enforced. Prepare the full baseline first, so no account loses MFA in between. [Security defaults](https://learn.microsoft.com/en-us/entra/fundamentals/security-defaults)

**Prepare**

- Create `idac-policy` and its Terraform stack, plus the emergency exclusion and pilot groups as role-assignable groups.
- Turn on the sign-in methods the policies require. Have every administrator register and test a phishing-resistant method first, because enforcing that policy too early can lock administrators out. [Administrator MFA](https://learn.microsoft.com/en-us/entra/identity/conditional-access/policy-admin-phish-resistant-mfa) test1, and in Prod the synced account the sign-ins use, register an MFA method.
- Check that the emergency exclusion group holds exactly that tenant's emergency accounts. **Changed December 21, 2026:** there is no separate check that every account the policies cover can complete MFA. Only the accounts in the sign-ins below sign in, and they register their methods in the step above. The check is listed in [Tests to consider for later releases](docs/future-tests.md).
- Find out how Prod's directory sync signs in. If it uses a user account, the MFA policy for all users covers it too, so settle how sync keeps working before enforcing anything.

**Roll out, in Dev, then Test, then Prod**

1. Create five policies in report-only mode: the four baseline policies (MFA for all users, phishing-resistant MFA for administrators, block legacy authentication, and block device code flow) and one that asks for a passkey to open `service-desk`. Microsoft allows policies to be created while security defaults are on, but not turned on. [Switching to Conditional Access](https://learn.microsoft.com/en-us/microsoft-365/admin/security-and-compliance/set-up-multi-factor-authentication?view=o365-worldwide)
2. Run the What If API against a fixed set of sign-in scenarios, and review real sign-ins. [What If API](https://learn.microsoft.com/en-us/graph/api/conditionalaccessroot-evaluate?view=graph-rest-1.0)
3. Replace security defaults with the four policies, using a release that changes nothing else. For this release, require approval on `dev-policy` too. In each tenant, wait until the `policy` job is asking for approval, turn security defaults off, approve at once, and watch `verify`. If enforcement fails, follow the recovery runbook immediately. Time the gap.
4. Enforce `service-desk`'s policy last, first for a pilot group and then for everyone, through separate releases. Register a passkey for test1 in each tenant before its pilot starts.

**Observation.** Microsoft recommends at least a week in report-only before enforcing a policy. This lab uses at most two days in Prod, with all five policies observed together, and records that as a lab exception: only the owner signs in, so a longer wait adds no sign-ins to review. Dev's sign-ins in report-only show first whether report-only policies collect results while security defaults are still on. [Plan a rollout](https://learn.microsoft.com/en-us/entra/identity/conditional-access/plan-conditional-access), [Report-only behavior](https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-conditional-access-report-only)

- **If they do,** all five policies are in report-only in Prod for up to two days before the four baseline policies are enforced.
- **If they do not,** record an exception for the four baseline policies. Validate them with What If and by enforcing them in Dev and Test, then turn them on at the Prod cutover. The one window of up to two days starts at the cutover: repeat the sign-ins against the enforced baseline while `service-desk`'s policy is observed in report-only. There is no second window.

The gate is a set of deliberate sign-ins, not elapsed time. In each tenant, make these sign-ins by hand: an administrator to the Azure portal, test1 to `service-desk`, test1 to the Azure CLI with a code typed on another device, an emergency account, and in Prod the synced account. What If alone covers the rest of its set: test2, and the older mail client, which cannot be tried by hand because no tenant has mailboxes. (**Changed December 21, 2026,** to keep the lab's testing small.) For each one, the policy results in the sign-in log must match the policies and controls What If gives for the same inputs; entries can take a while to appear. Report-only records what a policy would have done but blocks nothing and asks for no MFA, so blocks and MFA prompts are confirmed once the policy is enforced. The emergency accounts must get in with no policy applied. Fix any surprise and repeat before enforcing; under the exception above, the four baseline policies are instead checked in the window after the cutover. Dev and Test have no fixed wait. Any policy added later also starts in report-only and passes the same sign-ins before it is enforced. Phase 7 work may begin in Dev during the Prod observation.

**Microsoft-managed policies.** Once security defaults are off, Microsoft can add its own policies to licensed tenants. They start in report-only, Microsoft can turn them on after 30 days or sooner, and they cannot be deleted or renamed. After each cutover, list them, exclude the emergency accounts, and deliberately set each one to on or off. [Microsoft-managed policies](https://learn.microsoft.com/en-us/entra/identity/conditional-access/managed-policies)

**Policy rules.** A policy can never be created already enabled, and every policy must exclude the emergency group. A policy can target only an application that an earlier release created, because `policy` is planned before `deploy` runs. `idac-policy` has tenant-wide reach even when a policy targets a small group, and the same permissions can change security defaults. [Create policy](https://learn.microsoft.com/en-us/graph/api/conditionalaccessroot-post-policies?view=graph-rest-1.0), [Update security defaults](https://learn.microsoft.com/en-us/graph/api/identitysecuritydefaultsenforcementpolicy-update?view=graph-rest-1.0)

**Do not count on going back.** Security defaults cannot be turned on while any Conditional Access policy exists, even one that is off or in report-only. Microsoft-managed policies cannot be deleted, so once they appear there may be no way back. [Returning to security defaults](https://learn.microsoft.com/en-us/microsoft-365/admin/security-and-compliance/set-up-multi-factor-authentication?view=o365-worldwide)

- **Dropped December 21, 2026:** finding out in Dev whether security defaults can be restored after a cutover. It is listed in [Tests to consider for later releases](docs/future-tests.md).
- If a cutover goes wrong, fix the policies, using an emergency account if needed. Treat a return to security defaults as a bonus, not the plan.
- When licenses end, policies stay enforced but can only be viewed or deleted, not edited. Before a trial or subscription lapses, leave a baseline you can live with: the four policies on, the emergency accounts excluded, and every Microsoft-managed policy set on purpose.

**Done when**

- In all three tenants, the four baseline policies are enforced, and `service-desk`'s policy has been enforced for its pilot group and then for everyone. No account the baseline covers lost MFA for longer than the rehearsed window, and the observation results and any exception are recorded.
- Allowed, challenged, blocked, and excluded sign-ins behave as expected, and match the What If results.
- A policy without the emergency exclusion fails in CI.
- In Dev, an emergency account signs in and turns one policy off using the runbook, and the next release puts it back. (**Changed December 21, 2026:** the drill is no longer timed, and needs no second administrator account.)
- Every Microsoft-managed policy has a recorded decision.

**Evidence:** policy files, sign-in results, staged approvals, and the recovery drill.

### Phase 7 — Identity governance and access packages

**Licenses:** P2 covers access packages, access reviews, and separation of duties. Automatic assignment and lifecycle workflows need Entra ID Governance and are not required here. [Governance licensing](https://learn.microsoft.com/en-us/entra/id-governance/licensing-fundamentals)

**Build:** two access packages, “Service desk agent” and “Service desk administrator.” Each grants the matching role on both `service-desk`, for sign-in, and `service-desk-scim`, for the account. Give them rules for who can request, who approves, when access expires, and how often it is reviewed. Make them incompatible, so nobody can hold both. Python manages the packages, their policies, the application roles in them, and the incompatibility rule. Then remove the manual assignments from Phase 2.

- **Roles.** `service-desk` already has both roles. `service-desk-scim` gets them in this phase, which changes the guardrail that keeps a template's roles and Terraform's rule that leaves them as the template made them.
- **Short waits.** Keep the expiry and the first review short, about a day, so that both happen inside Dev's and Test's trials (see [Licenses and cost](#5-licenses-and-cost)).

**An administrator prepares the catalog.** Adding an application to a catalog with application permissions also requires `Application.ReadWrite.All`, which this pipeline never holds. In each tenant, an administrator creates the catalog, adds both applications, and gives `idac-deploy` the *Access package manager* role on that catalog. [Add catalog resources](https://learn.microsoft.com/en-us/graph/api/entitlementmanagement-post-resourcerequests?view=graph-rest-1.0)

Graph documents that role for app-only calls that create packages, add resource roles, and create assignment policies. The Terraform provider lists only the much broader `EntitlementManagement.ReadWrite.All`, so Python makes those calls itself. **Changed December 21, 2026:** the plan had Terraform manage packages if the role worked with it. The role can be proved only in a licensed tenant, and Dev and Test have licenses only during their 30-day trials, so finding out there that Terraform cannot use it would mean rewriting the code inside that window. Prove the role in Dev when Phase 7's tenant work starts. If even Python's direct calls are refused, do not widen the permission without a new decision. [Create access package](https://learn.microsoft.com/en-us/graph/api/entitlementmanagement-post-accesspackages?view=graph-rest-1.0), [Add resource roles](https://learn.microsoft.com/en-us/graph/api/accesspackage-post-resourcerolescopes?view=graph-rest-1.0), [Create assignment policy](https://learn.microsoft.com/en-us/graph/api/entitlementmanagement-post-assignmentpolicies?view=graph-rest-1.0)

**Done when**

- An eligible user requests access, is approved, signs in, and loses access at expiry with no manual step.
- A denied request grants nothing, an ineligible user cannot request, and a review can remove access.
- A user holding one package is refused the other.
- `idac-deploy` cannot add an application to the catalog or change another catalog.
- When access ends, the account in the sample web app is disabled.

**Evidence:** a trace from request to expiry, approval decisions, a review outcome, and proof of the resulting access.

### Phase 8 — Configuration drift detection

**Build:** a scan that runs on a schedule and after each release, using `idac-read` in each tenant. It has two parts:

- **Managed objects:** a read-only plan for the deploy and policy stacks and every Python adapter. Only the administrator can read the bootstrap state, so the administrator checks that stack separately.
- **Everything the pipeline does not manage:** unknown applications, and credentials, federated credentials, owners, and grants added by hand, including on the pipeline's own identities. Terraform does not report a credential that was never in its configuration, and that is one of the most important changes to catch.

Report each finding with severity, owner, evidence, and, from the audit log, who made the change. Microsoft lists the audit log as available on Free in the admin center, but describes reading it through Graph as needing P1 or P2; one read in Dev settles it (see [Things to prove](#7-things-to-prove-during-the-build)). Open one GitHub issue per finding without sensitive details, and close it when the drift is gone. Allow exceptions only with an expiry date. Track Microsoft-managed policies as known external objects, and alert if their state changes.

Report fields that cannot be read back, especially secrets, as unverifiable rather than equal. Ignore differences in ordering, defaults, generated IDs, and timestamps.

If a release is running in a tenant, the scan says so instead of reporting its changes as drift.

Never correct Test or Prod automatically. A person either redeploys the approved configuration or opens a pull request to accept the change.

GitHub turns off scheduled workflows in public repositories after 60 days without activity, so alert on a missing scan as well as a failed one. [Scheduled workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)

**Done when**

- The next scan finds a changed redirect URI, an excessive grant, a credential added by hand, and an edited Conditional Access policy, and names who made each change.
- Harmless differences are not reported.
- A failed or partial scan is reported as incomplete, never as clean.
- A fix goes through the normal pipeline, and the finding closes.

**Evidence:** a drift report with one critical and one harmless finding, an exception with an expiry date, and a completed fix.

### Phase 9 — Application decommissioning

**Build:** retirement as two ordinary releases, driven by the `lifecycle` value in the manifest. There is no separate workflow, so a retirement goes through Dev, Test, and Prod with the same approvals as any other change. Other releases cannot undo it, because the manifest itself says what state the application should be in.

| `lifecycle` | What the release does | How to undo it |
| --- | --- | --- |
| `active` | Normal operation | Not applicable |
| `retiring` | Turns off sign-in, stops new package requests, ends existing assignments, revokes grants, and removes the application from Conditional Access policies. Provisioning keeps running until the target accounts are disabled | Set it back to `active`. Grants need approval again, and users request access again |
| `retired` | Soft-deletes the application and its service principal, and deletes the empty access packages. The manifest stays as a record | Restore within 30 days, as described below |

**Before `retiring`,** check grants, assignments, access packages, certificates, outside users of the application, and recent sign-ins. No recorded activity is not enough reason to delete.

**During `retiring`,** the normal job order does the work: `deploy` turns off sign-in and ends access, `consent` revokes grants, and `policy` removes the Conditional Access references. A policy that targets only this application is deleted as a declared removal in the same pull request. Hiding a package is not enough, because a direct link still works; turn off new requests and settle any that are pending.

**Before `retired`,** the guardrail checks in each tenant that the quarantine period has passed, the target accounts are confirmed disabled, and no grants, assignments, pending requests, or Conditional Access policies still refer to the application. The length of the quarantine is a setting. In this lab it is about a day, because Dev and Test can finish only after Prod's quarantine has passed, and all of it has to fit inside their trials (see [Licenses and cost](#5-licenses-and-cost)). Its clock starts in each tenant when `verify` passes the `retiring` release. Unrelated releases do not reset it, and returning to `active` ends it.

Merge this second change only once the period has passed in Prod; any earlier, the plan refuses it. Limit each release to one retirement; linked applications count as one.

**Coming back from `retired`.** An administrator first restores the original application and service principal in all three tenants. One release then sets `lifecycle` back to `active` and lists their original object IDs, and Terraform imports them. CI refuses any other way out of `retired`, including a plain revert, and the guardrail refuses a plan that would create the application instead of importing it. Otherwise Terraform would build a new application with new IDs. [Terraform import blocks](https://developer.hashicorp.com/terraform/language/block/import)

The pipeline then recreates packages and grants from the manifests. Microsoft brings back the provisioning settings itself, which can take from 40 minutes to a day, so the adapter waits for them instead of creating a second job. Conditional Access policies start again in report-only, and users request access again.

Use `service-desk` and `service-desk-scim` together as the test case, because between them they have sign-in, grants, packages, and provisioning to unwind. Turn off sign-in only on `service-desk`, so that provisioning can finish. Restore both at the end, so the demonstration keeps working.

**Done when**

- Both applications go through both steps in all three tenants, and the target accounts are disabled before anything is deleted.
- These are all refused: going straight from `active` to `retired`, retiring too early, leaving `retired` by a plain revert, deleting the manifest file instead, and deleting a protected or unowned object.
- An unrelated release in between neither restores nor recreates anything.
- Both applications are restored within 30 days with their original IDs and are working again. Graph restores an application and its service principal separately, and it cannot restore access packages. [Restore deleted items](https://learn.microsoft.com/en-us/graph/api/directory-deleteditems-restore?view=graph-rest-1.0), [Recovery limits](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/delete-recover-faq)

**Evidence:** the approved request, dependency report, proof that accounts were disabled, and the restore drill. State plainly what cannot be recovered, such as credential values. A Git revert is not a full rollback.

### Phase 10 — AI agent identity and access governance

**Build:** one AI agent with its own Microsoft Entra Agent ID, managed by `idac-agent` through a Python adapter. Create a blueprint, its principal, and one agent identity, using federated credentials instead of secrets. Agent ID is available to all Entra customers and has Graph v1.0 endpoints. [Agent ID licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing), [Create blueprint](https://learn.microsoft.com/en-us/graph/api/agentidentityblueprint-post?view=graph-rest-1.0), [Create agent identity](https://learn.microsoft.com/en-us/graph/api/agentidentity-post?view=graph-rest-1.0)

- **Manifest:** purpose, human sponsor, technical owner, data classification, allowed tools, review date, and expiry date. CI rejects an agent without a sponsor or an expiry date.
- **Access:** an agent working on its own against a narrowly scoped test tool. Its identity is separate from the identity that deploys it and the one that grants its permissions.
- **Enforcement:** the tool checks authorization and asks for approval of sensitive actions. Nothing the model writes can change what it is allowed to do.
- **Expiry:** the test tool refuses an agent whose review or expiry date has passed, so access ends on time even if no workflow runs. The next approved release then disables the identity.
- **Off switch:** disabling the agent identity stops it. Tokens already issued can stay valid until they expire, so measure the real delay.
- **Retirement:** `retiring` disables the agent and revokes its grants. Deleting the agent needs wider permissions, so an administrator does it.

`idac-agent` needs `AgentIdentity.ReadWrite.All` because replacing a sponsor requires it. [Change a sponsor](https://learn.microsoft.com/en-us/graph/api/agentidentity-post-sponsors?view=graph-rest-1.0)

Microsoft's pages disagree about the blueprint's federated credential. The setup guide asks for `AgentIdentityBlueprint.AddRemoveCreds.All`, while the beta API reference lists `AgentIdentityBlueprint.Create`. Test the narrower one against the v1.0 endpoint before adding the other, and record the result. [Blueprint setup](https://learn.microsoft.com/en-us/entra/agent-id/create-blueprint?tabs=microsoft-graph-api), [Beta reference](https://learn.microsoft.com/en-us/graph/api/federatedidentitycredential-post?view=graph-rest-beta)

**Optional paid features.** Access packages, Conditional Access, and lifecycle workflows for agents need Microsoft 365 E7, or Agent 365 with at least Entra ID P1 or Microsoft 365 E3. Without them, CI checks the sponsor and dates, and the test tool enforces them. List the native governance features as not implemented. [Agent governance requirements](https://learn.microsoft.com/en-us/entra/id-governance/agent-id-governance-overview)

**Done when**

- The agent completes its task and is refused an unrelated resource and any attempt to widen its own access.
- Hostile instructions in its input cannot trigger an unauthorized tool call.
- Replacing the sponsor and using the off switch both work, and the off switch is timed.
- Access ends on the expiry date without a merge or a workflow run.
- Every action can be traced to the agent.

**Evidence:** an agent trust diagram, tool rules, allowed and refused calls, a sponsor change, and a retirement record.

### Optional extensions

These add breadth, not a missing capability. Start them only after Phase 10.

- Guest access to a package. Some actions need the Governance for guests add-on and a linked Azure subscription. [Guest licensing](https://learn.microsoft.com/en-us/entra/id-governance/microsoft-entra-id-governance-licensing-for-guest-users)
- An agent that acts on behalf of a signed-in user.
- Tenant Configuration Management monitors for settings outside this repository. They need P1 or P2. [Tenant Configuration Management](https://learn.microsoft.com/en-us/graph/api/resources/unified-tenant-configuration-management-api-overview?view=graph-rest-1.0)
- **An onboarding metrics report,** from the run and pull request history on GitHub: the time from a pull request opening to verified in Prod, how often a release gets through all three tenants on the first try, and how many steps of each onboarding a person does.
- **An "Onboard an application" issue form,** whose fields map to the application file: owners, sign-on mode, redirect addresses, and permissions with their reasons. A first version, with a runbook for the identity team, is on the branch `onboarding-form` (pull request 88, closed until then).
- **A "Roll back a release" runbook.** The usual answer is to revert the pull request and let a normal release run. It also covers what does not undo cleanly: a deleted application (Phase 9's 24-hour quarantine, then 30 days to restore), a revoked permission, and a certificate rollover. A first version is on the branch `docs/rollback-runbook` (pull request 87, closed until then).

## 5. Licenses and cost

| License | List price per user per month | Needed for |
| --- | --- | --- |
| Entra ID Free | $0 | Phases 0–5, once Phase 5 proves provisioning works on Free; Agent ID itself also needs nothing extra |
| Entra ID P1 | $7 | Provisioning logs, Conditional Access, custom roles, and reading sign-in logs through Graph |
| Entra ID P2 | $10 | Access packages, access reviews, and separation of duties; includes P1 |
| Entra ID Governance | $7, on top of P1 or P2 | Optional |
| Agent 365 | $15, on top of P1 or Microsoft 365 E3 | Optional agent governance |

Prices are for annual commitments as of December 2026; confirm them before buying. [Entra pricing](https://www.microsoft.com/en-us/security/business/microsoft-entra-pricing)

Licenses are bought per tenant. Five synthetic users in each of three tenants is 15 licenses, or $150 per month for P2. To spend less, Dev and Test use Entra ID P2 trials. Prod already has four P2 licenses. Count every account the policies cover there, including the synced ones. Count again in every tenant before Phase 6. **Decided December 21, 2026:** Prod keeps its four and gets no more. They are assigned to the administrator, test1, test2, and the synced account the sign-ins use. The policies also cover the owner's other Global Administrator account and three other synced accounts, which have none. That is a lab exception to Microsoft's terms, which expect a license for each account a policy covers; Conditional Access does not check, so the policies apply to them all the same.

**The trials in Dev and Test, decided December 21, 2026**

- **When.** Dev's trial starts once the code that Phases 7 to 9 can have without a license is merged. Test's starts once Dev's Phase 6 cutover has passed, so that it ends later too, as Test runs behind Dev.
- **One window.** Each tenant gets one 30-day trial. Everything there that needs a license has to fit in it: the rest of Phase 6, Phase 7, Phase 8's edited policy, and Phase 9's retirement and restore, which change or recreate policies and packages. So do the waits: Phase 7's expiry and review, Prod's quarantine, which has to pass before `retired` is merged, up to a day for provisioning to come back after a restore, and report-only for the restored policies. Keep each wait short, about a day. Phase 10 needs no license.
- **If the window is missed,** there is no second trial. Buying a license or two for a month is then the engineer's decision.
- **Billing.** Microsoft's trial can turn into a paid 12-month subscription unless it is cancelled. When starting each trial, record its end date and renewal terms, and turn off automatic renewal. [Trial terms](https://www.microsoft.com/en-us/security/business/identity-access/microsoft-entra-id)

## 6. Main risks

| Risk | Control |
| --- | --- |
| `idac-consent` is misused | Its own approval, `main` only, short job, blocked permissions, and drift alerts for unapproved grants |
| Conditional Access locks people out | Emergency accounts, forced exclusion, report-only first, rehearsed cutover, recovery drill |
| Security defaults cannot be restored after the cutover | A baseline that can safely stay in force. Restoring them is not tested: dropped December 21, 2026 |
| Two releases mix in one tenant | One release at a time per tenant, and a stale-release check |
| A change reaches the wrong tenant | Tenant ID checked in CI and before every write; each identity exists in one tenant only |
| Something is deleted by mistake | Declared removals, a limit per run, quarantine, and restore within 30 days |
| The public repository leaks something | Synthetic data only, sanitized summaries, private plans and state, secret scanning |
| The DNS account is taken over | MFA, transfer lock, automatic renewal, and emergency accounts that do not depend on the domain |
| One person writes and approves changes | Labeled as solo mode, with two-person settings ready to turn on |

## 7. Things to prove during the build

The documentation does not settle these. Test each one, record the result as a decision, and use the fallback if the answer is no.

| Question | Phase | Fallback |
| --- | --- | --- |
| What is the exact OIDC subject for an environment in the new format? | 0 | **Answered:** GitHub's API reports the prefix for this repository, and the sign-in test confirmed the whole value |
| Can `idac-read` plan with read-only access to state and locking turned off? | 0 | **Answered:** only once a state file exists, because Terraform creates a missing one even when planning. The setup creates it |
| Does the app management policy work with template applications and SAML certificates? | 1, 4 | Exempt those applications. **Answered: yes.** The policy is set (Phase 1), applications were made from both templates under it (Phase 2), and a SAML signing certificate is allowed if it lasts less than a year: a two-year one was refused with `CredentialInvalidLifetimeAsPerAppPolicy` (Phase 4) |
| Does the app management policy's rule for service principals cover this tenant's own service principals, or only those from other tenants? | 2 | Verify and the Phase 8 scan check service principals for secrets. **Answered:** it covers them. A secret on one was refused with `CredentialTypeNotAllowedAsPerAppPolicy` (run 49002134225) |
| Does `idac-deploy` own both halves of an application it creates from a template, or can it make itself the owner? | 2 | Add read-only `Directory.Read.All`, which Graph lists for adding a service principal owner; otherwise an administrator creates the pair. **Answered:** it owns both halves, for the gallery and non-gallery templates, and the service principal it adds to an application it registers (run 49002134225) |
| Can `idac-deploy` assign users to applications it owns? | 2 | Keep assigning test users by hand. **Answered: yes,** although Graph's permission table lists only `AppRoleAssignment.ReadWrite.All` (run 49002134225). The pipeline never does it. Test users are still given access by hand until Phase 7, and Phase 8 reports access given outside access packages |
| Can `idac-deploy` assign an existing claims policy without policy write access? | 4 | Assign it with Python, or in the bootstrap |
| Does provisioning to a custom SCIM endpoint work without P1? | 5 | Phase 5 stays open, and licenses are decided separately. Prod already has P2. **Answered: yes.** Free allows the job to be created, configured, and started, and in Dev's trial on December 16, 2026 it created, disabled, and enabled a user on demand. On December 18, 2026 the pipeline's job, on its scheduled cycles in Dev, created test1's account, disabled it when test1 lost access, enabled the same account again, and carried an update, with no duplicate. On December 19, 2026 in Dev, a broken connection stopped the release before the job started, and the replaced secret and the paused job were both recovered. The same day, a token, an account, and a disabled account survived a restart of the app, and a replaced secret or a connection turned off refused an issued token at once. Test was connected the same way on December 19, 2026, with its own secret, which does not work in Dev, and its job created test1's account. The deletion-spike test was dropped: see [Tests to consider for later releases](docs/future-tests.md) |
| Can Graph set up workload identity federation for a non-gallery provisioning application, and does it work with the sample app? | 5 | **Answered December 16, 2026: no.** Entra's template for these applications offers two methods only, a bearer token and OAuth2 client credentials, and the admin center shows the same two. Use client credentials, as Phase 5 describes |
| Can a custom role tied to a consent policy replace `AppRoleAssignment.ReadWrite.All`? | 6 | Keep the current identity |
| Do report-only policies collect results while security defaults are on? | 6 | Use the exception described in Phase 6 |
| Can security defaults be restored once Microsoft-managed policies exist? | 6 | Keep the baseline enforced; it stays in force after licenses end. **Not tested:** dropped on December 21, 2026, and listed in [Tests to consider for later releases](docs/future-tests.md) |
| Can the catalog's *Access package manager* role create packages, resource roles, and assignment policies through Graph? | 7 | Widen nothing without a new decision. **Changed December 21, 2026:** this asked whether Terraform could use the role. Packages are now managed with Python from the start |
| Does Graph return the directory audit log in a tenant on Free? | 8 | Show who made a change only where there is a license: Prod, and Dev and Test during their trials |
| Does `AgentIdentityBlueprint.Create` cover the blueprint's federated credential? | 10 | Add `AgentIdentityBlueprint.AddRemoveCreds.All` |

## 8. First work items

1. Record what already exists in Prod, and put it on the protected list. **Done December 11, 2026.** Access packages could not be read; check them before Phase 7.
2. Secure the emergency, domain, DNS, and GitHub accounts. **Done December 11, 2026.**
3. Add the repository layout, schemas, protections, and offline CI. **Done December 11, 2026.**
4. Bootstrap Dev, and get one read-only job signing in from GitHub. **Done December 11, 2026.**
5. Deploy the first version of `service-desk` to Dev with the guardrails, plan comparison, and interruption tests.
6. Run the same bootstrap for Test and Prod, then extend the pipeline through both.
7. Finish the [Phase 0 guide](docs/phases/phase-0-guide.md), hand everything to Codex for review, fix what it finds, and get its sign-off. This completes Phase 0.

## 9. When the project is complete

- The same commit has moved through Dev, Test, and Prod for every capability, with no stored deployment secret.
- Every phase's “Done when” list is met, with evidence and a tested recovery procedure.
- Every phase has a guide for rebuilding it by hand, and Codex has signed it off.
- The README explains the architecture, links each phase to its evidence, and separates what is built from what is planned.
- A maintained list records manual administrator and vendor steps, fields that cannot be verified, beta and preview APIs, and licensed features that were not implemented.

Keep all evidence synthetic and sanitized.
