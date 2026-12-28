# Phase 8: what was built, and how to build it by hand

**In progress, ahead of its turn.** Phases 6 and 7 are not closed yet. Under the plan's rule for working ahead, Phase 8's code is written now, and it changes no tenant. Nothing runs it until Phase 8's tenant work starts, after Phase 7 is signed off. This guide records each step as it is done, and the steps still to come are listed in section 5. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 8 finds where each tenant differs from the files: a setting changed in the admin center, a secret or a grant added by hand, a policy edited. It changes nothing itself. A person either releases the files again, or changes them through a pull request to accept what the tenant holds.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [The scan of what the pipeline manages](#2-the-scan-of-what-the-pipeline-manages) | ✅ Merged on December 22, 2026. Nothing runs it yet |
| 3 | [What the pipeline does not manage](#3-what-the-pipeline-does-not-manage) | ✅ Merged on December 22, 2026. Nothing runs it yet |
| 4 | [The workflow, the issues, and who made each change](#4-the-workflow-the-issues-and-who-made-each-change) | ✅ Merged on December 22, 2026. Nothing runs it yet |
| 5 | [Still to do](#5-still-to-do) | ⏳ |
| 6 | [Problems found, and how they were fixed](#6-problems-found-and-how-they-were-fixed) | None yet |
| 7 | [Done when, and where it stands](#7-done-when-and-where-it-stands) | ⏳ |

## 1. Decisions made with the engineer

- **Work ahead of the trials** (December 21, 2026). Phase 8's code may be merged before Phases 6 and 7 close, as long as merging it changes no tenant. Until Phase 8 starts, it stays switched off: no schedule, no scan after each release, no alert for a missing scan, and no read that needs a permission not given yet. The plan has said so since pull request 70.
- **What waits for the trials** (December 21, 2026, agreed with Codex). The edited Conditional Access policy, which is a fault injection and so is tried in Dev, and the Microsoft-managed policies, which only a licensed tenant has. Who made each change waits for them too, if Graph does not answer the audit log on Free.
- **What else the scan reports** (December 22, 2026). Earlier phases said Phase 8 would report a certificate or outside trust added to a pipeline identity (the threat model), access given other than through a package (Phase 2), and grants nobody approved (Phase 3). Section 3 covers all three.
- **Three pieces of code** (December 22, 2026). First the scan of what the pipeline manages (section 2). Then what it does not manage, with the objects it knows about and the exceptions (section 3). Then the workflow, the issues, who made each change, and the alert for a missing scan (section 4).

## 2. The scan of what the pipeline manages

✅ **Merged on December 22, 2026** (pull request 75). Nothing runs it yet: section 4 has the workflow.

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
- evidence: everything read, values included, in `drift/<env>/<time>-<run>.json` in the tenant's private evidence container.

The log and the job's outputs name keys, fields, and permissions, never values. A changed redirect URI shows as `critical: update module.application["service-desk"].azuread_application.this (web)`.

**Incomplete, never clean.** A part that cannot be read is listed as incomplete, with the reason, and the run fails (section 4). The other parts are still read, and their findings are kept. When the deploy stack cannot be planned, the parts that need it (`applications`, `sign-on`, `provisioning`, and `packages`) are listed as not read. The scan reports `clean` only when every part was read and nothing differs.

**What it does not report:** differences in order, defaults, generated IDs, and timestamps. Terraform and each part already ignore them, which is why a release's `verify` passes in every tenant.

`verify` and the scan run the same checks of each application: they were moved into one function, `check_applications`, so the two cannot drift apart. `verify` stops at its first difference; the scan reads everything.

**By hand,** as the tenant's administrator, from the repository folder:

1. Plan the deploy stack without a lock, as in the [Phase 1 guide](phase-1-guide.md#6-the-first-approved-edit-and-a-queue-behind-it). Each change it lists is drift.
2. Plan the policy stack the same way. Save its values in a file outside the repository, such as `$env:TEMP\policy.tfvars.json`: `environment`, `tenant_id`, `groups` (the environment file's `groups`), and `applications` (the client ID of each application a policy names, by key). Then, from `terraform\stacks\policy`, after `terraform init` as in step 1, run `terraform plan -lock=false "-var-file=$env:TEMP\policy.tfvars.json"`. Each change it lists is drift.
3. In the admin center, for each file in `applications/`, under **App registrations** > the application: **Certificates & secrets** shows no client secret or certificate, and its **Federated credentials** tab shows only the managed identity the file names; **Owners** lists only `idac-deploy`; and **Authentication** allows accounts in this organizational directory only. Under **Enterprise applications**, it is listed, **Properties** shows **Assignment required?** as **Yes**, and **Owners** lists only `idac-deploy`.
4. For grants, SAML certificates, provisioning, and packages, make the checks in the guides that built them: [Phase 3](phase-3-guide.md#3-granting-and-revoking), [Phase 4](phase-4-guide.md), [Phase 5](phase-5-guide.md), and [Phase 7](phase-7-guide.md#3-the-package-code).

## 3. What the pipeline does not manage

✅ **Merged on December 22, 2026** (pull request 76). Nothing runs it yet.

Terraform reports only what it made, so these parts of the scan look at everything else in the tenant. They come after the parts in section 2, and their findings have the same severity, owner, ID, and evidence.

| Part | What it finds | Severity |
| --- | --- | --- |
| `outside-applications` | An application no file manages, that is neither one of the pipeline's identities nor a known object | **High** |
| `outside-policies` | A Conditional Access policy the policy stack did not make, and that is not known. A known policy, such as a Microsoft-managed one, in another state than the one recorded for it | **High**. **Low** for a known policy that no longer exists |
| `pipeline-identities` | On `idac-read`, `idac-deploy`, `idac-consent`, or `idac-policy`, or on their enterprise applications: a secret or certificate; an owner; or a trust other than the one GitHub environment each trusts | **Critical**. **High** for an identity that no longer trusts its environment |
| `graph-grants` | Every Graph permission granted in the tenant, to anything. The `grants` part checks the pipeline's applications; this checks the rest. A pipeline identity must hold exactly what `bootstrap/terraform/permissions.json` gives it. Anything else that holds a permission no file gives it is reported, including delegated permissions that one person consented to | **Critical**. **High** for one a pipeline identity is missing |
| `access` | Each user, group, or application given a role on one of the pipeline's applications other than through an access package. In a tenant that no package file lists, that is everyone given one | **High** |

`outside-policies` is not read when the policy stack's plan failed, and `graph-grants` and `access` are not read when the deploy stack's plan failed, since each needs what that plan read.

**Every other Graph grant.** The scan lists every application permission granted on Microsoft Graph, and every delegated grant, in two reads. A grant made by hand, or by a misused `idac-consent`, to anything outside the files is therefore reported, whoever holds it.

**A pipeline identity's trust.** Each identity must trust one subject: GitHub's name for this repository, followed by `:environment:` and its own environment, such as `dev-read`. The scan learns the repository's part from its own sign-in, so no file has to record it.

**`policies/drift.json`** holds two lists:

- **known**, for each tenant: objects outside the pipeline that are expected there. Each has a type (`application`, `servicePrincipal`, or `conditionalAccessPolicy`), its object ID, and why it is there. A policy also has its state, so that a Microsoft-managed policy that turns itself on is reported. The protected objects in `policies/protected-objects.json` are known too.
- **exceptions**: findings accepted until a date. Each has the tenant, the finding's ID, the reason, and the date it expires. Until then, the finding is listed as excepted, apart from the rest. After it, the finding is reported again, and the scan notes that the exception expired. When the scan read everything, an exception that matches no finding is noted too, so it can be removed.

No tenant has anything known or excepted yet. Phase 8's first scan in each tenant shows what to record.

**What CI refuses:** an object known twice in one tenant; a finding excepted twice; a known policy without its state, or a state on anything else; and an exception without an expiry date.

**Each pipeline identity's permissions** moved from `bootstrap/terraform/main.tf` into `bootstrap/terraform/permissions.json`, which Terraform and the scan both read. The bootstrap plans exactly what it did before, and its Terraform tests check that.

**What it needs.** `idac-read` already holds every permission these parts read with: `Application.Read.All` for applications, owners, trusts, and application permissions; `Directory.Read.All` for delegated grants; and `Policy.Read.All` for Conditional Access policies. In a tenant that a package file lists, `access` also reads who holds each package, with the `EntitlementManagement.Read.All` that the tenant's catalog brings (Phase 7 guide, section 5).

**By hand,** as the tenant's administrator, in the Entra admin center:

1. **Applications:** **App registrations** > **All applications**. Each one is in `applications/`, with `idac:<key>` as its notes; one of the four `idac-` identities; or protected or known.
2. **Policies:** **Conditional Access** > **Policies**. Each one is named `idac:<key>` for a file in `policies/conditional-access/`, or is known, in the state recorded for it.
3. **The pipeline's identities:** for each `idac-` identity under **App registrations**, **Certificates & secrets** shows no secret or certificate; its **Federated credentials** tab shows one credential, for GitHub Actions, whose subject ends in `:environment:` and the identity's own environment; and **Owners** is empty. Under **Enterprise applications**, the identity has no owner either.
4. **Grants:** under **Enterprise applications** > each enterprise application > **Permissions**, only the pipeline's applications, its identities, and known objects hold Microsoft Graph permissions. Each identity holds exactly what `bootstrap/terraform/permissions.json` lists, and `idac-read` also `EntitlementManagement.Read.All` in a tenant that records a catalog. To list every holder at once, in PowerShell:

   ```powershell
   $graph = az ad sp show --id 00000003-0000-0000-c000-000000000000 --query id -o tsv
   az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$graph/appRoleAssignedTo?`$select=principalDisplayName" --query "value[].principalDisplayName" -o tsv | Sort-Object -Unique
   ```

5. **Access:** under **Enterprise applications** > each of the pipeline's applications > **Users and groups**, everyone listed holds the role through an access package (**ID Governance** > **Entitlement management** > **Access packages** > the package > **Assignments**). Before Phase 7's packages, everyone listed was given access by hand.

## 4. The workflow, the issues, and who made each change

✅ **Merged on December 22, 2026** (pull request 77). Nothing runs it yet: only a person can start it, and nobody will until Phase 8's tenant work starts.

**The workflow.** `.github/workflows/drift.yml` scans Dev, Test, and Prod side by side, each through `drift-environment.yml`, which has two jobs:

| Job | Signs in as | What it does |
| --- | --- | --- |
| `scan` | `idac-read`, in the `<env>-read` environment | Runs `python -m entra_iac drift scan <env>`. It saves the report to evidence as `drift/<env>/<time>-<run>.json`, and passes the findings on. It succeeds whenever it saved the report, even an incomplete one |
| `issues` | Nothing: it holds only the run's GitHub token, which can write issues | Runs `python -m entra_iac drift issues <env>`. It runs only on `main`, and even when the scan stopped, but not when a person cancelled the run. It fails when the scan was incomplete or stopped, so that GitHub reports the run as failed |

**Never during a release.** Each tenant's scan waits in that tenant's release queue (`entra-dev`, `entra-test`, or `entra-prod`). A scan never runs while a release is changing the tenant, and a release waits for a scan to finish. So a release's changes are never reported as drift.

**Switched off until Phase 8 starts.** Only a person can start it (`workflow_dispatch`). The comment at the top of `drift.yml` holds the two triggers that Phase 8's tenant work adds: a daily schedule, and a run after each release (`workflow_run`). The missing-scan check and the keep-alive below act only on a scheduled run. Who made a change is read only once `idac-read` may read the audit log.

**One issue for each finding,** with the label `drift`, which the job makes if it is missing. Its title is `Drift in <env>: <severity>: <what differs>`. Its body gives the severity, the owner, the tenant, what differs, who made the change, the run, the evidence file, the finding's ID, and what to do. Its last line names the tenant, the finding, and the part, and that is how the next scan finds it. An issue without the label, which anyone could open, is never taken for one.

- A finding that has no open issue gets one.
- An open issue closes, with a comment, when a scan that read its part in full no longer finds the difference, or when `policies/drift.json` accepts it for a while. If its part could not be read, it stays open.
- An incomplete or stopped scan gets one issue, `Drift scan in <env> is incomplete`, listing each part not read and why. It closes after the next scan that reads everything.

Nothing is ever put right automatically. A person releases the files again, removes what was added by hand, changes the files through a pull request, or adds an exception.

**Who made each change.** For each finding about a directory object, the scan reads the last 30 days of the directory audit log and reports the last change to that object. It gives who made it: an account by its name in the environment file, such as `test1`, or else its object ID; one of the pipeline's identities by name; or another application by its client ID. Then it gives what Entra calls the change, and the day. It never shows a sign-in name.

It reads the log only once `bootstrap/terraform/permissions.json` gives `idac-read` `AuditLog.Read.All`, which is one of Phase 8's tenant steps. Until then, each finding says that who made it is not known yet. The read is filtered by date alone, which is the filter Graph documents, and the scan finds each object in the entries itself. A refused read leaves who unknown, and does not make the scan incomplete. Microsoft describes reading the log through Graph as needing P1 or P2. One read in Dev settles whether Free answers it.

**A missing scan.** GitHub turns off a schedule after 60 days without activity in a public repository. So each scheduled run turns the workflow on again through GitHub's API, as the published keep-alive actions do. GitHub does not say that this restarts the 60 days, so the scan also checks. A scheduled scan that finds the last scan in its tenant's evidence more than 26 hours old opens an issue, `Drift scans in <env> were missing`, which a person closes once they have checked the workflow is on. GitHub sends a failed scheduled run's notification to whoever last changed its schedule ([events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)).

**By hand,** once Phase 8 starts:

1. Run a scan: on GitHub, **Actions** > **Drift scan** > **Run workflow**, on `main`.
2. Read the result in the run's summary, one line for each finding, and in **Issues**, filtered by the `drift` label.
3. Find who made a change: in the Entra admin center, **Monitoring & health** > **Audit logs**. Set the date range, and filter by **Target** with the object's ID from the finding.
4. Put it right, keep it, or accept it for a while, as the issue says. The next scan closes the issue.

## 5. Still to do

Each step that touches a tenant needs the engineer's approval, and starts only once Phase 7 is signed off. Each is recorded here as it is done.

| Step | Where | Status |
| --- | --- | --- |
| The scan of what the pipeline manages | Code | ✅ Section 2 |
| What the pipeline does not manage: applications and Conditional Access policies no file manages; secrets, trusts, and owners on the pipeline's own identities; every other Graph grant; access given other than through a package; the outside objects the scan knows about, including the Microsoft-managed policies and their states; and exceptions, each with an expiry date | Code | ✅ Section 3 |
| Record each tenant's known objects in `policies/drift.json`, from its first scan | All three | ⏳ |
| The workflow, run only by hand until Phase 8 starts; one issue per finding, closed when the drift is gone; who made each change, from the audit log; and the alert for a missing scan | Code | ✅ Section 4 |
| Read the directory audit log once in Dev, to learn whether Graph answers it on Free | Dev | ⏳ Waiting for the engineer's approval |
| Give `idac-read` `AuditLog.Read.All`: add it to `bootstrap/terraform/permissions.json`, and run `entra-iac bootstrap <env> identities` in each tenant. Then add the schedule and the run after each release to `drift.yml` | All three | ⏳ |
| The done-when items, starting in Dev, with the edited Conditional Access policy inside Dev's trial | All three | ⏳ |

## 6. Problems found, and how they were fixed

None yet.

## 7. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| The next scan finds a changed redirect URI, an excessive grant, a credential added by hand, and an edited Conditional Access policy, and names who made each change | ⏳ The scan reports each of the four as critical: sections 2 and 3, which also cover a credential on the pipeline's own identities. Who made each change comes from the audit log once `idac-read` may read it: section 4 |
| Harmless differences are not reported | ⏳ |
| A failed or partial scan is reported as incomplete, never as clean | ⏳ The scan does this, opens an issue for it, and fails the run: sections 2 and 4 |
| A fix goes through the normal pipeline, and the finding closes | ⏳ An issue closes when a scan that read its part in full no longer finds the difference: section 4 |

**Evidence the plan asks for:** a drift report with one critical and one harmless finding, an exception with an expiry date, and a completed fix. All still to come.
