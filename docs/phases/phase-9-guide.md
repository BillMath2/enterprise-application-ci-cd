# Phase 9: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phases 6, 7, and 8 are not closed yet. Under the plan's rule for working ahead, Phase 9's code is written now, and it changes no tenant. CI refuses any lifecycle but `active` until Phase 9's tenant work starts, so nothing in it can run before then. This guide records each step as it is done, and the steps still to come are listed in section 3. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 9 retires an application in two ordinary releases, driven by the `lifecycle` value in its file. `retiring` takes away sign-in, access, and grants, and starts a quarantine. `retired` soft-deletes the application once the quarantine has passed. Coming back means restoring the original objects and importing them. There is no separate workflow, so a retirement goes through Dev, Test, and Prod with the same approvals as any other change.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [Retiring](#2-retiring) | 🔧 In review in pull request 78. No application is retiring |
| 3 | [Still to do](#3-still-to-do) | ⏳ |
| 4 | [Problems found, and how they were fixed](#4-problems-found-and-how-they-were-fixed) | None yet |
| 5 | [Done when, and where it stands](#5-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Phase 9's code may be merged before Phases 6 to 8 close, as long as merging it changes no tenant. The plan has said so since pull request 70.
- **The quarantine is about a day** (December 21, 2026). Dev and Test can finish only after Prod's quarantine has passed, and all of it has to fit inside their 30-day trials.
- **One switch keeps it off** (December 22, 2026). `RETIREMENT_STARTED` in `src/entra_iac/guardrails.py` is `False`. While it is, CI refuses any lifecycle but `active`, and `verify` keeps no quarantine records. Phase 9's tenant work sets it to `True`.
- **Three pieces of code** (December 22, 2026). First `retiring` (section 2). Then `retired`, with the checks before anything is deleted, and coming back. Then the access packages: closed while their application is retiring, and deleted once it is retired.

## 2. Retiring

🔧 **In review** in pull request 78. No application is retiring, and CI refuses one until Phase 9's tenant work starts.

**What a release does for a `retiring` application,** in the usual order of jobs:

| Job | What it does |
| --- | --- |
| `plan` | Reports what still depends on the application (below), and plans the rest |
| `deploy` | Terraform keeps the application, and turns off sign-in to its enterprise application. An application that provisions accounts in that tenant keeps sign-in on, so that provisioning can finish disabling them |
| `consent` | Revokes every Graph grant the application holds: a retiring application wants none |
| `policy` | Nothing of its own. CI refuses a Conditional Access policy or a What If sign-in that still names the application, so the pull request that sets `retiring` takes it out of them. A policy that targets only that application is deleted in the same pull request, as a removal approved in advance in `policies/approved-removals.json` |
| `verify` | Checks the application as it checks an active one: one application and one enterprise application, no secret or certificate, and `idac-deploy` as the only owner. Then it starts the quarantine |

Its SAML certificates stay as its file lists them until it is retired. The provisioning job is left running. The access packages that grant its roles come in the third piece.

**The quarantine** is the setting `QUARANTINE` in `src/entra_iac/lifecycle.py`: 24 hours. In each tenant, it starts when `verify` first passes with the application retiring. `verify` records that as an evidence file named `retirements/<env>/<key>/<time>-retiring-<run>.json`. Unrelated releases add nothing and restart nothing. When the application is set back to `active`, the next `verify` records `<time>-active-<run>.json`, which ends it, and a later retirement starts a new one. Only the names are read, never the files. `verify`'s summary says when the application may be retired in that tenant.

**What still depends on it.** In each tenant, `plan` reports, for each retiring application:

- the Graph grants it holds;
- how many users, groups, and applications have been given access to it, and how many of those users are guests;
- the access package files that grant its roles;
- its certificates, and when the last one ends;
- whether anyone signed in to it in the last 30 days.

The report is saved as `plans/<run>/dependencies.json`, and its lines are in the run's summary, for whoever approves the release. Reading sign-ins needs `AuditLog.Read.All`, which `idac-read` gets in Phase 8, and P1 or P2. Until then, the report says it could not look. No recorded activity is not enough reason to delete an application.

**What CI refuses:**

- any lifecycle but `active`, until Phase 9's tenant work starts;
- `retireWith` naming the application itself, or one that does not exist;
- two applications linked by `retireWith` with different lifecycles;
- more than one retirement under way at a time, where linked applications count as one.

`retireWith` is new and optional. It names the application one is retired and restored with. `service-desk-scim` will name `service-desk` when Phase 9's tenant work starts.

**By hand,** as the tenant's administrator, for the application being retired:

1. **What depends on it.** In the Entra admin center, under **Enterprise applications** > the application:
   - **Permissions** lists its grants;
   - **Users and groups** lists who has access, and the **User type** column shows guests;
   - **Single sign-on** lists its SAML certificates;
   - **Sign-in logs**, for the last 30 days, shows who signed in.

   Under **ID Governance** > **Entitlement management** > **Access packages**, search for the application in each package's resources.
2. **Turn off sign-in,** unless it provisions accounts in this tenant: **Properties** > **Enabled for users to sign-in?** > **No** > **Save**.
3. **Revoke its grants,** as in the [runbook for revoking a permission](../runbooks/revoke-a-permission.md).
4. **Take it out of Conditional Access:** under **Conditional Access** > **Policies**, open each policy that names it, and remove it from **Target resources**. Delete a policy that targets only this application.
5. **Start the quarantine:** note the date and time. It may be retired a day later.

## 3. Still to do

Each step that touches a tenant needs the engineer's approval, and starts only once Phase 8 is signed off. Each is recorded here as it is done.

| Step | Where | Status |
| --- | --- | --- |
| `retiring`: sign-in turned off, grants revoked, the dependency report, and the quarantine | Code | 🔧 Section 2 |
| `retired`: the checks before the soft-delete, which are the quarantine, the target accounts disabled, and no grants, assignments, pending requests, or Conditional Access policies left; one retirement in each release; and coming back by importing the original IDs, never by creating new ones | Code | ⏳ |
| Access packages: no new requests, assignments ended, and pending requests settled while retiring; empty packages deleted once retired | Code | ⏳ |
| Set `RETIREMENT_STARTED` to `True`, and give `service-desk-scim` `"retireWith": "service-desk"` | Code | ⏳ When Phase 9's tenant work starts |
| Retire `service-desk` and `service-desk-scim`, then restore both | Dev, Test, then Prod | ⏳ Dev and Test inside their trials |

## 4. Problems found, and how they were fixed

None yet.

## 5. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| Both applications go through both steps in all three tenants, and the target accounts are disabled before anything is deleted | ⏳ |
| These are all refused: going straight from `active` to `retired`, retiring too early, leaving `retired` by a plain revert, deleting the manifest file instead, and deleting a protected or unowned object | ⏳ Deleting the manifest file is already refused: a plan that would delete an application stops |
| An unrelated release in between neither restores nor recreates anything | ⏳ An unrelated release leaves the quarantine as it is: section 2 |
| Both applications are restored within 30 days with their original IDs and are working again | ⏳ |

**Evidence the plan asks for:** the approved request, the dependency report, proof that the accounts were disabled, and the restore drill. All still to come.
