# Phase 7: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phase 6 is not closed yet. Under the plan's rule for working ahead, Phase 7's code is written now, and it changes no tenant until Phase 6 is signed off. The tenant work then happens inside Dev's and Test's P2 trials. This guide records each step as it is done, and the steps still to come are listed in section 3. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 7 gives access to the sample service desk through access packages. A person asks for a package, someone approves, and the access ends on its own. A review can also take it away. It builds on the applications from [Phase 2](phase-2-guide.md) and the provisioning from [Phase 5](phase-5-guide.md): when access ends, the account in the sample app is disabled.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [The package files](#2-the-package-files) | 🔧 In review in pull request 71. No package file yet |
| 3 | [Still to do](#3-still-to-do) | ⏳ |
| 4 | [Problems found, and how they were fixed](#4-problems-found-and-how-they-were-fixed) | None yet |
| 5 | [Done when, and where it stands](#5-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Code for Phases 7 to 10 may be merged before Phase 6 closes, as long as merging it changes no tenant. Until its phase starts, it stays switched off, and the jobs that deploy today's changes never read its files. Tenant work and each phase's close stay in order. The plan has said so since pull request 70.
- **Python manages the packages, not Terraform** (December 21, 2026). The Terraform provider lists only the broad `EntitlementManagement.ReadWrite.All`, and Graph documents the catalog's narrow *Access package manager* role for every call a package needs. That role can be tried only in a licensed tenant, so Dev and Test can try it only during their trials. Finding out then that Terraform cannot use it would mean rewriting the code inside the 30 days. The role is tried in Dev when Phase 7's tenant work starts. If even Python's direct calls are refused, nothing is widened without a new decision.
- **Short waits** (December 21, 2026). Access expires after about a day, and the first review comes within about a day, so that both happen inside the trials.
- **The trials** (December 21, 2026). Each tenant gets one 30-day trial. Microsoft's trial can turn into a paid 12-month subscription unless it is cancelled, so when each one starts, its end date and renewal terms are recorded and automatic renewal is turned off. See the plan's [Licenses and cost](../../entra-identity-as-code-implementation-plan.md#5-licenses-and-cost).

## 2. The package files

🔧 **In review** in pull request 71. Each package is a file in `governance/access-packages/`, checked against `schemas/access-package.schema.json`. No file exists yet, so `python -m entra_iac validate` reports `0 access package(s)`, and no tenant has a package.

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

**Why there is no package file yet.** The plan's two packages, "Service desk agent" and "Service desk administrator," each grant a role on `service-desk`, for sign-in, and on `service-desk-scim`, for the account in the sample app. `service-desk` already has the `Agent` and `Administrator` roles. `service-desk-scim` has none yet, so CI would refuse both files. Its roles change a tenant, so they wait for Phase 7's tenant work, and the two files come with them (section 3). They will look like this:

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

## 3. Still to do

Each step that touches a tenant needs the engineer's approval, and starts only once Phase 6 is signed off. Each is recorded here as it is done.

| Step | Where | Status |
| --- | --- | --- |
| The Python adapter: read the catalog, then plan, apply, and verify the packages, their roles, their policies, and which packages exclude each other. Switched off until Phase 7's tenant work starts | Code | ⏳ |
| The administrator's catalog step in the bootstrap: the catalog, both applications in it, and *Access package manager* on it for `idac-deploy`. Merged as code, and run only once the trial has started | Code | ⏳ |
| Try the *Access package manager* role from `idac-deploy` | Dev | ⏳ |
| Give `service-desk-scim` its `Agent` and `Administrator` roles, which changes the guardrail that keeps a template's roles and Terraform's rule that leaves them as the template made them. Add the two package files | All three | ⏳ |
| Remove the assignments made by hand in Phase 2 | All three | ⏳ |

## 4. Problems found, and how they were fixed

None yet.

## 5. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| An eligible user requests access, is approved, signs in, and loses access at expiry with no manual step | ⏳ |
| A denied request grants nothing, an ineligible user cannot request, and a review can remove access | ⏳ CI already requires who can request and a review: section 2 |
| A user holding one package is refused the other | ⏳ CI already refuses an incompatibility declared only one way: section 2 |
| `idac-deploy` cannot add an application to the catalog or change another catalog | ⏳ |
| When access ends, the account in the sample web app is disabled | ⏳ |

**Evidence the plan asks for:** a trace from request to expiry, approval decisions, a review outcome, and proof of the resulting access. All still to come.
