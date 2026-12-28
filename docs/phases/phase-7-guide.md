# Phase 7: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phase 6 is not closed yet. Under the plan's rule for working ahead, Phase 7's code is written now, and it changes no tenant until Phase 6 is signed off. The tenant work then happens inside Dev's and Test's P2 trials. This guide records each step as it is done, and the steps still to come are listed in section 6. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 7 gives access to the sample service desk through access packages. A person asks for a package, someone approves, and the access ends on its own. A review can also take it away. It builds on the applications from [Phase 2](phase-2-guide.md) and the provisioning from [Phase 5](phase-5-guide.md): when access ends, the account in the sample app is disabled.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [The package files](#2-the-package-files) | ✅ Merged on December 21, 2026. No package file yet |
| 3 | [The package code](#3-the-package-code) | ✅ Merged on December 21, 2026 |
| 4 | [What the release does](#4-what-the-release-does) | ✅ Merged on December 21, 2026. No tenant has a package yet |
| 5 | [The catalog](#5-the-catalog) | ✅ Merged on December 22, 2026. No tenant has a catalog yet |
| 6 | [Still to do](#6-still-to-do) | ⏳ |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | One so far |
| 8 | [Done when, and where it stands](#8-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Code for Phases 7 to 10 may be merged before Phase 6 closes, as long as merging it changes no tenant. Until its phase starts, it stays switched off, and the jobs that deploy today's changes never read its files. Tenant work and each phase's close stay in order. The plan has said so since pull request 70.
- **Python manages the packages, not Terraform** (December 21, 2026). The Terraform provider lists only the broad `EntitlementManagement.ReadWrite.All`, and Graph documents the catalog's narrow *Access package manager* role for every call a package needs. That role can be tried only in a licensed tenant, so Dev and Test can try it only during their trials. Finding out then that Terraform cannot use it would mean rewriting the code inside the 30 days. The role is tried in Dev when Phase 7's tenant work starts. If even Python's direct calls are refused, nothing is widened without a new decision.
- **Short waits** (December 21, 2026). Access expires after about a day, and the first review comes within about a day, so that both happen inside the trials.
- **The administrator makes the catalog by hand** (December 21, 2026). Entitlement management refuses the Azure CLI's sign-in, which the other setup steps use, so a script would need another tool and a new consent in every tenant. The setup script only lets `idac-read` read the catalog once it is recorded. See section 5.
- **The trials** (December 21, 2026). Each tenant gets one 30-day trial. Microsoft's trial can turn into a paid 12-month subscription unless it is cancelled, so when each one starts, its end date and renewal terms are recorded and automatic renewal is turned off. See the plan's [Licenses and cost](../../entra-identity-as-code-implementation-plan.md#5-licenses-and-cost).

## 2. The package files

✅ **Merged on December 21, 2026** (pull request 71). Each package is a file in `governance/access-packages/`, checked against `schemas/access-package.schema.json`. No file exists yet, so `python -m entra_iac validate` reports `0 access package(s)`, and no tenant has a package.

| Field | What it says |
| --- | --- |
| `key` | Matches the file name |
| `displayName` | What people see when they ask for access |
| `purpose` | Why the package exists |
| `roles` | Each role the package grants: an application the pipeline makes, and a role in that application's file. A package can hold nothing else: no groups, sites, directory roles, or permissions |
| `requestors` | Who can ask for it, by account name in the environment file, such as `test1`. Nobody else can |
| `approvers` | Who approves each request |
| `expiresAfter` | How long access lasts once given: days, such as `P1D`, or hours, such as `PT8H` |
| `review` | How often the people holding it are reviewed (`week`, `month`, `quarter`, `half-year`, or `year`), and who reviews them |
| `incompatibleWith` | Packages nobody may hold together with this one |
| `environments` | The tenants that have the package. A tenant left out has none |

**What CI refuses:** a package without requestors, approvers, an expiry, or a review; a role on an application the pipeline does not make, or that is not `active`; a role the application's file does not list; an incompatible package that does not name this one back, does not exist, or is this one; a tenant that has the package without recording, in its environment file, every account the package names; and a key that is not its file's name.

**Why there is no package file yet.** The plan's two packages, "Service desk agent" and "Service desk administrator," each grant a role on `service-desk`, for sign-in, and on `service-desk-scim`, for the account in the sample app. `service-desk` already has the `Agent` and `Administrator` roles. `service-desk-scim` has none yet, so CI would refuse both files. Its roles change a tenant, so they wait for Phase 7's tenant work, and the two files come with them (section 6). They will look like this:

```json
{
  "key": "service-desk-agent",
  "displayName": "Service desk agent",
  "purpose": "Agents of the sample service desk: sign-in, and an account in the app",
  "roles": [
    { "application": "service-desk", "role": "Agent" },
    { "application": "service-desk-scim", "role": "Agent" }
  ],
  "requestors": ["test1"],
  "approvers": ["admin"],
  "expiresAfter": "P1D",
  "review": { "every": "week", "reviewers": ["admin"] },
  "incompatibleWith": ["service-desk-administrator"],
  "environments": []
}
```

**By hand,** check a package file the way CI does, from the repository folder:

```powershell
$env:PYTHONPATH = "src"
python -m entra_iac validate
```

It prints `OK` and the number of each kind of file, or one `FAIL` line for each problem.

## 3. The package code

✅ **Merged on December 21, 2026** (pull request 72). `src/entra_iac/packages.py` reads the pipeline's catalog, plans each tenant's packages from the files, and makes the changes. The release calls it only in a tenant that a package file lists (section 4). The requests follow the examples in Microsoft's Graph v1.0 reference, and the unit tests answer them the same way. They are tried against a real catalog in Dev once it exists.

**What it reads,** as `idac-read` in a plan or verify, or as `idac-deploy` before it writes:

| Read | Request |
| --- | --- |
| The applications in the catalog, with their roles | `GET .../catalogs/<catalog>/resources?$expand=roles,scopes` |
| The packages in the catalog | `GET .../accessPackages?$filter=catalog/id eq '<catalog>'` |
| The roles in each package | `GET .../accessPackages/<id>?$expand=resourceRoleScopes($expand=role,scope)` |
| Each package's policy | `GET .../assignmentPolicies?$filter=accessPackage/id eq '<id>'`, then each by ID |
| The packages each one excludes | `GET .../accessPackages/<id>/incompatibleAccessPackages` |

`...` is `https://graph.microsoft.com/v1.0/identityGovernance/entitlementManagement`. A list that cannot be read stops the plan, because it is not an empty one.

**How it knows its own.** Display names are not unique, so each package's description ends with `(idac:<key>)`. A role is known by its ID, which Terraform works out from the application's key and the role's name. Python works out the same ID, and a Terraform test pins one, so CI fails if the two ever differ.

**What stops the plan.** The catalog holding anything other than the pipeline's applications. A package without the key in its description, or two with one key. A role in a package that no application's file lists. A package with more than one policy. A package excluding one the pipeline does not manage. A package that no file gives this tenant: it has to be retired, which Phase 9 adds. An application missing from the catalog, or a role the catalog does not have yet. A role has to be released before a package can grant it.

**What it changes,** in this order: make packages, rename them, add and remove roles, make and replace policies, then add and remove which packages exclude each other. Each change goes to the evidence with Entra's answer, and the logs name keys, roles, and account names, never IDs. A refused change stops the run at once, and a change that got no answer is recorded as unknown; nothing is tried again.

**Each policy** is named `idac:<key>` and is always the same apart from the file's values:

| Setting | Value |
| --- | --- |
| Who can ask | Only the file's `requestors`, by object ID from the environment file. They ask for themselves; nobody asks for them, and nobody chooses their own dates |
| Approval | Required, in one stage, by the file's `approvers`. A request not decided in a day is refused |
| Expiry | The file's `expiresAfter` |
| Review | On, at the file's frequency, by its `reviewers`. Each review is open for a day, and the first starts an hour after the policy is made. A replaced policy keeps its review date. Access stays if nobody answers |

Anything changed by hand in a policy's requestors, approvers, expiry, review, or request settings shows in the next plan, and the next release puts the file's values back.

**By hand,** once the catalog exists, as the tenant's administrator, for each file:

1. In the Entra admin center, open **ID Governance** > **Entitlement management** > **Access packages** > **New access package**.
2. **Basics**: the name is the file's `displayName`, the description is its `purpose` followed by ` (idac:<key>)`, and the catalog is the pipeline's.
3. **Resource roles**: **+ Applications**, pick `service-desk` and `service-desk-scim`, and give each the file's role.
4. **Requests**: **For users in your directory** > **Specific users and groups**, and add the file's `requestors`. **Require approval**: **Yes**, one stage, **Specific approvers** and the file's `approvers`, decided within 1 day. **Enable new requests**: **Yes**.
5. **Lifecycle**: assignments expire after the file's number of days or hours. **Require access reviews**: **Yes**, starting in about an hour, at the file's frequency, for 1 day, with **Specific reviewer(s)** and the file's `reviewers`. If reviewers don't respond: **No change**.
6. **Review + create** > **Create**.
7. For a package with `incompatibleWith`: open it, then **Separation of duties** > **Add** the other package. Do the same on the other package.

These steps are checked against the admin center when the catalog exists in Dev.

**Check,** in the admin center: **ID Governance** > **Entitlement management** > **Access packages**, filtered to the pipeline's catalog. Each package the files give this tenant is listed once, with `(idac:<key>)` at the end of its description. The Azure CLI cannot make this check; section 5 says why.

## 4. What the release does

✅ **Merged on December 21, 2026** (pull request 73). Packages are part of the `deploy` job, the way provisioning is, so Prod's approval of `deploy` covers them:

| Job | What it does with packages |
| --- | --- |
| `plan`, as `idac-read` | Reads the catalog and lists the package changes with Terraform's. The digest that the approval covers includes them, and the packages they go to |
| `deploy`, as `idac-deploy` | Reads the catalog again and stops before changing anything if it differs from the plan. After Terraform and provisioning, it makes the changes, saves each request and Entra's answer in `deployments/<commit>/<run>/packages.json`, and reads them back for up to about a minute |
| `verify`, as `idac-read` | Fails while any package differs from its file. Otherwise it reports each one: the roles it grants, who can ask, who approves, how long access lasts, how often it is reviewed and by whom, and what nobody may also hold |

**Only where a file lists the tenant.** A tenant that no package file lists, and that records no catalog, never reads one, so none of its identities needs a new permission until then. A tenant that one lists must record its catalog's ID as `catalogId` in its environment file. From Phase 9, a tenant that records one reads it even when no package file is left, so that a package whose file has gone is deleted ([Phase 9 guide](phase-9-guide.md#4-access-packages)). CI refuses a package file for a tenant without one, and two tenants cannot share one.

**By hand,** there is nothing more to do than section 3's steps. The release's summary for `verify` shows the line for each package.

## 5. The catalog

✅ **Merged on December 22, 2026** (pull request 74). No tenant has a catalog yet. Each tenant gets one in Phase 7's tenant work, once it has its licenses: Dev and Test during their trials, and then Prod, which already has its licenses.

**Why by hand.** Entitlement management refuses the Azure CLI's sign-in, which every other setup step uses. The CLI's token for Graph carries no `EntitlementManagement` permission (checked on December 21, 2026), and a report of the same refusal is still open with Terraform's provider ([issue 1069](https://github.com/hashicorp/terraform-provider-azuread/issues/1069)). A script would need another tool, and a new consent for that tool in every tenant, for three steps done once in each. The plan already gives the catalog to the administrator. The pipeline's own identities are not affected: they sign in as applications, with permissions of their own.

**What the setup script does.** Once `environments/<env>.json` records `catalogId`, `entra-iac bootstrap <env> identities` also gives `idac-read` `EntitlementManagement.Read.All`, so that `plan` and `verify` can read the catalog. For a tenant without one, it plans exactly what it did before. A Terraform test checks both.

**By hand,** as the tenant's administrator, in the Entra admin center:

1. **ID Governance** > **Entitlement management** > **Catalogs** > **New catalog**. Name: `idac`. Description: `Access packages the pipeline manages. Holds only service-desk and service-desk-scim.` **Enabled**: **Yes**. **Enabled for external users**: **No**. Then **Create**.
2. Open the catalog > **Resources** > **Add resources** > **Applications**. Choose `service-desk` and `service-desk-scim`, then **Add**. Add nothing else: a plan stops if the catalog holds anything other than the pipeline's applications.
3. **Roles and administrators** > **Add access package managers**. Choose `idac-deploy`, then **Select**. If the list offers no applications, see below.
4. Copy the catalog's ID from its overview, and record it in `environments/<env>.json` as `"catalogId": "<ID>"`.
5. From the repository folder, run `entra-iac bootstrap <env> identities`. The preview must list only `idac-read`'s new permission: an update to its registration, and one new role assignment. Then run it again with `--apply`, and type the environment's name.
6. Commit the environment file through a pull request.

These steps are checked against the admin center when Dev's catalog is made.

**If the admin center will not give `idac-deploy` the role.** Microsoft says a service principal can hold a catalog role, but not whether the admin center can give it one. Graph can, in one request:

```http
POST https://graph.microsoft.com/v1.0/roleManagement/entitlementManagement/roleAssignments

{
  "principalId": "<deployObjectId from environments/<env>.json>",
  "roleDefinitionId": "7f480852-ebdc-47d4-87de-0d8498384a83",
  "appScopeId": "/AccessPackageCatalog/<catalog ID>"
}
```

`7f480852-ebdc-47d4-87de-0d8498384a83` is *Access package manager*. The Azure CLI cannot send this request either. Microsoft Graph PowerShell can, once the administrator consents to `EntitlementManagement.ReadWrite.All` for it. That consent changes the tenant, so it is asked for first, and recorded here if it is used. [Assign a catalog role](https://learn.microsoft.com/en-us/graph/api/rbacapplication-post-roleassignments?view=graph-rest-1.0)

**Check:** in the catalog, **Resources** lists exactly the two applications, and **Roles and administrators** lists `idac-deploy` as an access package manager. **App registrations** > `idac-read` > **API permissions** lists `EntitlementManagement.Read.All`, granted, along with its four other permissions.

## 6. Still to do

Each step that touches a tenant needs the engineer's approval, and starts only once Phase 6 is signed off. Each is recorded here as it is done.

| Step | Where | Status |
| --- | --- | --- |
| The package code: read the catalog, plan the packages, their roles, their policies, and which packages exclude each other, and make the changes | Code | ✅ Section 3 |
| Call it from the release: `plan` and `verify` read the catalog, and `deploy` makes the changes, only in a tenant that a package file lists | Code | ✅ Section 4 |
| Let `idac-read` read the catalog once the tenant records it, through the setup script's identities step | Code | ✅ Section 5 |
| Make the catalog by hand, with both applications in it and `idac-deploy` as its access package manager. Record its ID, and run the identities step again. Only once the tenant has its licenses | All three | ⏳ |
| Try the *Access package manager* role from `idac-deploy`, including the two requests Phase 9 adds: cancelling a request, and asking to remove an assignment | Dev | ⏳ |
| Give `service-desk-scim` its `Agent` and `Administrator` roles, which changes the guardrail that keeps a template's roles and Terraform's rule that leaves them as the template made them. Add the two package files | All three | ⏳ |
| Remove the assignments made by hand in Phase 2 | All three | ⏳ |

## 7. Problems found, and how they were fixed

| Problem | Why | Fix |
| --- | --- | --- |
| The setup script cannot make the catalog with the Azure CLI, as the other setup steps do | Entitlement management refuses the CLI's sign-in: its token for Graph carries no `EntitlementManagement` permission. A report of the same refusal is still open | The administrator makes the catalog in the admin center, and the script only adds `idac-read`'s permission (section 5) |

## 8. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| An eligible user requests access, is approved, signs in, and loses access at expiry with no manual step | ⏳ |
| A denied request grants nothing, an ineligible user cannot request, and a review can remove access | ⏳ CI already requires who can request and a review: section 2 |
| A user holding one package is refused the other | ⏳ CI already refuses an incompatibility declared only one way, and the code sets it on both packages: sections 2 and 3 |
| `idac-deploy` cannot add an application to the catalog or change another catalog | ⏳ |
| When access ends, the account in the sample web app is disabled | ⏳ |

**Evidence the plan asks for:** a trace from request to expiry, approval decisions, a review outcome, and proof of the resulting access. All still to come.
