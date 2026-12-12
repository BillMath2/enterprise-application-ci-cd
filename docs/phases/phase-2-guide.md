# Phase 2: what was built, and how to build it by hand

**In progress.** Sections marked ⏳ are not finished yet.

Phase 2 gives each managed application an enterprise application in each tenant, closed until someone is given access, and adds two applications made from Microsoft's templates. Use this guide to review what was done, or to rebuild it without the scripts. It builds on [Phase 0](phase-0-guide.md) and [Phase 1](phase-1-guide.md), whose values are used here too.

An app registration defines an application. Its enterprise application, which Microsoft Graph calls a service principal, is that application's presence in one tenant. Users are given access to it, it appears in My Apps, and permissions, single sign-on, and provisioning attach to it in later phases.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 2 found out first](#1-what-phase-2-found-out-first) | ✅ Answered. ⏳ Clean-up fix not yet run |
| 2 | [Enterprise applications](#2-enterprise-applications) | ⏳ Not yet built |
| 3 | [Applications made from templates](#3-applications-made-from-templates) | ⏳ Not yet built |
| 4 | [Problems found, and how they were fixed](#4-problems-found-and-how-they-were-fixed) | Ongoing |

## 1. What Phase 2 found out first

✅ **Answered on December 12, 2026, in run 49002134225.** An earlier run stopped at its first step: see section 4.

Microsoft's documentation leaves three questions open, and the design depends on the answers. Only a GitHub job can sign in as `idac-deploy`, so a new `enterprise` job in the **Drills** workflow asks Entra directly, in Dev. It deletes everything it makes.

| Question | Answer |
| --- | --- |
| Does `idac-deploy` own an enterprise application it adds, and both halves of an application it makes from a template? | **Yes**, for all three kinds, once Entra has recorded the new application's owner. So it needs no new permission |
| Does the tenant's rule against client secrets cover this tenant's own enterprise applications? | **Yes.** Entra refused the secret with `CredentialTypeNotAllowedAsPerAppPolicy` |
| Can `idac-deploy` give anyone access to an application it owns? | **Yes, unexpectedly.** Entra let it give an application a role on the drill's own application. Graph's permission table lists only `AppRoleAssignment.ReadWrite.All` for this, but Entra lets an owner do it. See section 4 |

After this run, the drill stopped trying to give access, because that question is answered. It now also removes what an earlier run left behind before it starts, and checks that each deletion really happened.

| Drill | Passes if | Why it matters |
| --- | --- | --- |
| Register an application, naming `idac-deploy` as its owner as Terraform does. Wait until Entra shows that owner, then add its enterprise application without naming one, trying for up to a minute | `idac-deploy` is the only owner of both | Adding an owner to an enterprise application needs `Directory.Read.All`, which `idac-deploy` does not have. If it does not become the owner on its own, the build has to change |
| Make an application from the non-gallery template, as `service-desk-scim` will be | `idac-deploy` is the only owner of both halves | The same question for applications made from a template |
| Make an application from the gallery template for the Microsoft Entra SAML Toolkit, as `saml-demo` will be | The same | The same |
| Add a client secret to the first enterprise application | Entra refuses because of the tenant's rule from Phase 1 | Microsoft does not say whether the rule covers this tenant's own enterprise applications |

The templates are Microsoft's: `8adf8e6e-67b2-4cf2-a259-e3dc5476c621` is the non-gallery template, named "Custom", and `229946b9-a9fb-45b8-9531-efa47453ac9e` is the Microsoft Entra SAML Toolkit. Their IDs are the same in every tenant.

## 2. Enterprise applications

⏳ **Not yet built.** Every managed application gets an enterprise application in each tenant. `idac-deploy` is its only owner, and **Assignment required** is on, so nobody can use the application until an administrator gives them access.

## 3. Applications made from templates

⏳ **Not yet built.** `saml-demo` comes from the gallery template and `service-desk-scim` from the non-gallery template. A template makes both halves at once.

## 4. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The drill's first run stopped at its first step. Entra refused, with HTTP 403, to let `idac-deploy` add an enterprise application for the application it had just registered | Entra had not yet recorded `idac-deploy` as the new application's owner: the next run, which waited, succeeded | The drill now waits until Entra shows the owner, tries again for a minute, prints Entra's reason, and carries on with the templates whatever happens |
| The drill said it had removed everything, but two of its applications were still in Dev: one from each run | Just after an application is made, Entra can answer "not found" to a request to delete it, before it has recorded the application everywhere. The drill took that answer to mean the application was gone. The two had no enterprise application, secret, or permission | The drill now counts "not found" only when it is seen again after a wait, and at its start removes what an earlier run left behind, if `idac-deploy` owns it |
| `idac-deploy` can give anyone access to an application it owns | Entra lets an owner give an application's roles to users, groups, and applications. Graph's permission table does not say so | It cannot reach Microsoft Graph or any application it does not own, so this adds nothing beyond what an owner can already do. The pipeline never does it. Until Phase 7, an administrator gives the test users access by hand; Phase 7 moves access to access packages, and Phase 8's scan reports access given any other way |
