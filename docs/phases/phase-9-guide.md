# Phase 9: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phases 6, 7, and 8 are not closed yet. Under the plan's rule for working ahead, Phase 9's code is written now, and it changes no tenant. CI refuses any lifecycle but `active` until Phase 9's tenant work starts, so nothing in it can run before then. This guide records each step as it is done, and the steps still to come are listed in section 4. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 9 retires an application in two ordinary releases, driven by the `lifecycle` value in its file. `retiring` takes away sign-in, access, and grants, and starts a quarantine. `retired` soft-deletes the application once the quarantine has passed. Coming back means restoring the original objects and importing them. There is no separate workflow, so a retirement goes through Dev, Test, and Prod with the same approvals as any other change.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [Retiring](#2-retiring) | ✅ Merged on December 22, 2026. No application is retiring |
| 3 | [Retired, and coming back](#3-retired-and-coming-back) | 🔧 In review in pull request 79. No application is retired |
| 4 | [Still to do](#4-still-to-do) | ⏳ |
| 5 | [Problems found, and how they were fixed](#5-problems-found-and-how-they-were-fixed) | None yet |
| 6 | [Done when, and where it stands](#6-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Phase 9's code may be merged before Phases 6 to 8 close, as long as merging it changes no tenant. The plan has said so since pull request 70.
- **The quarantine is about a day** (December 21, 2026). Dev and Test can finish only after Prod's quarantine has passed, and all of it has to fit inside their 30-day trials.
- **One switch keeps it off** (December 22, 2026). `RETIREMENT_STARTED` in `src/entra_iac/guardrails.py` is `False`. While it is, CI refuses any lifecycle but `active`, and `verify` keeps no quarantine records. Phase 9's tenant work sets it to `True`.
- **Three pieces of code** (December 22, 2026). First `retiring` (section 2). Then `retired`, with the checks before anything is deleted, and coming back (section 3). Then the access packages: closed while their application is retiring, and deleted once it is retired.

## 2. Retiring

✅ **Merged on December 22, 2026** (pull request 78). No application is retiring, and CI refuses one until Phase 9's tenant work starts.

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

## 3. Retired, and coming back

🔧 **In review** in pull request 79. No application is retired, and CI refuses one until Phase 9's tenant work starts.

**What a release does for a `retired` application.** Terraform no longer keeps it, so the plan would delete its application, its enterprise application, and what belongs to them. Entra keeps a deleted application, and its enterprise application, for 30 days. The plan lets Terraform delete them only if all of the following hold in that tenant. It checks them as `idac-read` before anyone approves the release.

- **The quarantine has passed.** An application that was never retiring here, such as one set straight from `active` to `retired`, cannot be deleted.
- **Only one retirement in the release,** where linked applications count as one.
- **`idac-deploy` is the only owner** of both objects. A protected object is refused as before.
- **Nothing depends on it.** It holds no grants, nobody has access to it, and no Conditional Access policy includes or excludes it.
- **The accounts it provisions are disabled.** The sample app reports how many of its accounts are active, without names, at its provisioning address, and that must be 0. A tenant where it provisions nothing has nothing to check here.

Pending requests for its access packages are checked with the packages, in the third piece. After Terraform deletes them, `deploy` records the original IDs as evidence, in a file named `retirements/<env>/<key>/<time>-retired-<run>-app-<ID>-sp-<ID>.json`. The application's file stays in `applications/` as the record.

**Coming back.** Only the original objects can come back:

1. An administrator restores the application, and then its enterprise application, in each tenant (below).
2. One release sets `lifecycle` back to `active`, and lists both objects' IDs under `restore` for every tenant.
3. Terraform imports them.

The plan refuses `restore` IDs that differ from those recorded when it was retired in that tenant. It also refuses a plan that would make the application again instead, which is what a plain revert would do, since that would give it new IDs. The consent job then grants what its file asks for again, and the access packages are made again. Entra brings back the provisioning job and its settings itself, which can take from 40 minutes to a day. Until then, the provisioning adapter waits, and `verify` says so, instead of making a second job. Conditional Access policies that name it start again in report-only, and people request access again.

**What cannot come back:** a client secret's value, if it had one (the pipeline's applications have none); Graph grants and access packages, which are made again rather than restored; and anything after 30 days.

**What CI refuses,** comparing each pull request with `main` and each push to `main` with the commit before it:

- going from `active` straight to `retired`;
- leaving `retired` other than to `active` with `restore` listed for every tenant, which includes a plain revert;
- deleting a retired application's file;
- `restore` on an application that is not `active`, or together with `adoptObjectId`.

CI's checks job now fetches the repository's history for this comparison.

**By hand,** as the tenant's administrator:

1. **Before deleting,** check what the plan checks. Under **Enterprise applications** > the application, **Permissions**, **Users and groups**, and **Owners** must show no grants, nobody given access, and only `idac-deploy`. No Conditional Access policy may name it. For an application that provisions accounts, open its provisioning address in a browser: `accounts.active` must be 0.
2. **Delete it:** **App registrations** > the application > **Delete**. Its enterprise application is deleted with it.
3. **Restore it,** within 30 days: **App registrations** > **Deleted applications** > the application > **Restore app registration**. Then, if its enterprise application did not come back with it, **Enterprise applications** > **Deleted applications** > the enterprise application > **Restore**. Note both object IDs. They are the same as before.
4. **Check:** both show their original object IDs and client ID, and the release that lists them under `restore` plans to import them, not to create anything.

These steps are checked against the admin center when Dev's restore is done.

## 4. Still to do

Each step that touches a tenant needs the engineer's approval, and starts only once Phase 8 is signed off. Each is recorded here as it is done.

| Step | Where | Status |
| --- | --- | --- |
| `retiring`: sign-in turned off, grants revoked, the dependency report, and the quarantine | Code | ✅ Section 2 |
| `retired`: the checks before the soft-delete, which are the quarantine, the target accounts disabled, and no grants, assignments, or Conditional Access policies left; one retirement in each release; and coming back by importing the original IDs, never by creating new ones | Code | 🔧 Section 3 |
| Access packages: no new requests, assignments ended, and pending requests settled while retiring; no pending requests before the soft-delete; empty packages deleted once retired | Code | ⏳ |
| Set `RETIREMENT_STARTED` to `True`, and give `service-desk-scim` `"retireWith": "service-desk"` | Code | ⏳ When Phase 9's tenant work starts |
| Retire `service-desk` and `service-desk-scim`, then restore both | Dev, Test, then Prod | ⏳ Dev and Test inside their trials |

## 5. Problems found, and how they were fixed

None yet.

## 6. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| Both applications go through both steps in all three tenants, and the target accounts are disabled before anything is deleted | ⏳ The plan refuses to delete one while any account it provisions is active: section 3 |
| These are all refused: going straight from `active` to `retired`, retiring too early, leaving `retired` by a plain revert, deleting the manifest file instead, and deleting a protected or unowned object | ⏳ CI and the plan refuse each of them: section 3. A plan that would delete an active application stops, as before |
| An unrelated release in between neither restores nor recreates anything | ⏳ An unrelated release leaves the quarantine as it is: section 2 |
| Both applications are restored within 30 days with their original IDs and are working again | ⏳ Only the recorded originals can come back, imported: section 3 |

**Evidence the plan asks for:** the approved request, the dependency report, proof that the accounts were disabled, and the restore drill. All still to come.
