# Phase 8: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phases 6 and 7 are not closed yet. Under the plan's rule for working ahead, Phase 8's code is written now, and it changes no tenant. Nothing runs it until Phase 8's tenant work starts, after Phase 7 is signed off. This guide records each step as it is done, and the steps still to come are listed in section 3. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 8 finds where each tenant differs from the files: a setting changed in the admin center, a secret or a grant added by hand, a policy edited. It changes nothing itself. A person either releases the files again, or changes them through a pull request to accept what the tenant holds.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [The scan of what the pipeline manages](#2-the-scan-of-what-the-pipeline-manages) | 🔧 In review in pull request 75. Nothing runs it yet |
| 3 | [Still to do](#3-still-to-do) | ⏳ |
| 4 | [Problems found, and how they were fixed](#4-problems-found-and-how-they-were-fixed) | None yet |
| 5 | [Done when, and where it stands](#5-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Phase 8's code may be merged before Phases 6 and 7 close, as long as merging it changes no tenant. Until Phase 8 starts, it stays switched off: no schedule, no scan after each release, no alert for a missing scan, and no read that needs a permission not given yet. The plan has said so since pull request 70.
- **What waits for the trials** (December 21, 2026, agreed with Codex). The edited Conditional Access policy, which is a fault injection and so is tried in Dev, and the Microsoft-managed policies, which only a licensed tenant has. Who made each change waits for them too, if Graph does not answer the audit log on Free.
- **Three pieces of code** (December 22, 2026). First the scan of what the pipeline manages (section 2). Then what it does not manage, with the objects it knows about and the exceptions. Then the workflow, the issues, who made each change, and the alert for a missing scan.

## 2. The scan of what the pipeline manages

🔧 **In review** in pull request 75. Nothing runs it yet: the workflow comes in a later piece (section 3).

`python -m entra_iac drift <env>` signs in as `idac-read` and reads what a release's `plan` and `verify` read. It changes nothing, and it takes no lock on either state. Each difference is a finding.

**What it reads,** in this order:

| Part | What it finds | Severity |
| --- | --- | --- |
| `terraform` | A plan of the deploy stack: each application or enterprise application that differs from its file, or is missing | **Critical** for its redirect URIs (`web`), single-page and public client settings, sign-in audience, identifier URIs, API, owners, and whether people must be given access; for any change to a trust; and for anything Terraform would delete or replace. **Low** for descriptions, tags, and links. **High** for anything else, and for something missing |
| `policies` | A plan of the policy stack: each Conditional Access policy that differs from its file | **Critical** |
| `applications` | What `verify` checks: a secret or certificate; an owner other than `idac-deploy`; a trust its file does not name; accounts from other tenants; access without being given it; and anything but one application and one enterprise application | **Critical**. **Low** for an enterprise application missing from the list in the admin center. **High** for a SAML certificate problem |
| `sign-on` | A SAML application signing with a certificate other than the one its file marks active | **High** |
| `provisioning` | Provisioning settings or a job that differ from the file | **High** |
| `grants` | A Graph permission that no file asks for, or one a file asks for that is missing | **Critical** for one too many. **Low** for one missing, which takes nothing away from anyone |
| `packages` | An access package, its roles, its policy, or its exclusions differing from its file, in a tenant a package file lists | **High** |

**Each finding has:**

- a severity: critical, high, or low;
- an owner: the application file's `technicalOwner`, or `identity-team` for policies and packages;
- an ID, the same for the same difference in every scan and different in each tenant, so that a later scan can find the finding's issue again;
- evidence: everything read, values included, in `drift/<run>/<env>.json` in the tenant's private evidence container.

The log and the job's outputs name keys, fields, and permissions, never values. A changed redirect URI shows as `critical: update module.application["service-desk"].azuread_application.this (web)`.

**Incomplete, never clean.** A part that cannot be read is listed as incomplete, with the reason, and the scan fails. The other parts are still read, and their findings are kept. When the deploy stack cannot be planned, the parts that need it (`applications`, `sign-on`, `provisioning`, and `packages`) are listed as not read. The scan reports `clean` only when every part was read and nothing differs.

**What it does not report:** differences in order, defaults, generated IDs, and timestamps. Terraform and each part already ignore them, which is why a release's `verify` passes in every tenant.

`verify` and the scan run the same checks of each application: they were moved into one function, `check_applications`, so the two cannot drift apart. `verify` stops at its first difference; the scan reads everything.

**By hand,** as the tenant's administrator, from the repository folder:

1. Plan the deploy stack without a lock, as in the [Phase 1 guide](phase-1-guide.md#6-the-first-approved-edit-and-a-queue-behind-it). Each change it lists is drift.
2. Plan the policy stack the same way. Save its values in a file outside the repository, such as `$env:TEMP\policy.tfvars.json`: `environment`, `tenant_id`, `groups` (the environment file's `groups`), and `applications` (the client ID of each application a policy names, by key). Then, from `terraform\stacks\policy`, after `terraform init` as in step 1, run `terraform plan -lock=false "-var-file=$env:TEMP\policy.tfvars.json"`. Each change it lists is drift.
3. In the admin center, for each file in `applications/`, under **App registrations** > the application: **Certificates & secrets** shows no client secret or certificate, and its **Federated credentials** tab shows only the managed identity the file names; **Owners** lists only `idac-deploy`; and **Authentication** allows accounts in this organizational directory only. Under **Enterprise applications**, it is listed, **Properties** shows **Assignment required?** as **Yes**, and **Owners** lists only `idac-deploy`.
4. For grants, SAML certificates, provisioning, and packages, make the checks in the guides that built them: [Phase 3](phase-3-guide.md#3-granting-and-revoking), [Phase 4](phase-4-guide.md), [Phase 5](phase-5-guide.md), and [Phase 7](phase-7-guide.md#3-the-package-code).

## 3. Still to do

Each step that touches a tenant needs the engineer's approval, and starts only once Phase 7 is signed off. Each is recorded here as it is done.

| Step | Where | Status |
| --- | --- | --- |
| The scan of what the pipeline manages | Code | 🔧 Section 2 |
| What the pipeline does not manage: unknown applications and Conditional Access policies; secrets, trusts, owners, and grants on the pipeline's own identities; the outside objects it knows about, including the Microsoft-managed policies and their states; and exceptions, each with an expiry date | Code | ⏳ |
| The workflow, run only by hand until Phase 8 starts; one issue per finding, closed when the drift is gone; who made each change, from the audit log; and the alert for a missing scan | Code | ⏳ |
| Read the directory audit log once in Dev, to learn whether Graph answers it on Free | Dev | ⏳ Waiting for the engineer's approval |
| Give `idac-read` `AuditLog.Read.All`, then turn on the schedule and the scan after each release | All three | ⏳ |
| The done-when items, starting in Dev, with the edited Conditional Access policy inside Dev's trial | All three | ⏳ |

## 4. Problems found, and how they were fixed

None yet.

## 5. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| The next scan finds a changed redirect URI, an excessive grant, a credential added by hand, and an edited Conditional Access policy, and names who made each change | ⏳ The scan reports each of the four as critical: section 2. Who made each change is still to come |
| Harmless differences are not reported | ⏳ |
| A failed or partial scan is reported as incomplete, never as clean | ⏳ The scan does this: section 2 |
| A fix goes through the normal pipeline, and the finding closes | ⏳ |

**Evidence the plan asks for:** a drift report with one critical and one harmless finding, an exception with an expiry date, and a completed fix. All still to come.
