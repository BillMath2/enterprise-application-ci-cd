# Phase 2: what was built, and how to build it by hand

**In progress.** Sections marked ⏳ are not finished yet.

Phase 2 gives each managed application an enterprise application in each tenant, closed until someone is given access, and adds two applications made from Microsoft's templates. Use this guide to review what was done, or to rebuild it without the scripts. It builds on [Phase 0](phase-0-guide.md) and [Phase 1](phase-1-guide.md), whose values are used here too.

An app registration defines an application. Its enterprise application, which Microsoft Graph calls a service principal, is that application's presence in one tenant. Users are given access to it, it appears in My Apps, and permissions, single sign-on, and provisioning attach to it in later phases.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 2 found out first](#1-what-phase-2-found-out-first) | ⏳ Run once; running again |
| 2 | [Enterprise applications](#2-enterprise-applications) | ⏳ Not yet built |
| 3 | [Applications made from templates](#3-applications-made-from-templates) | ⏳ Not yet built |
| 4 | [Problems found, and how they were fixed](#4-problems-found-and-how-they-were-fixed) | Ongoing |

## 1. What Phase 2 found out first

⏳ **First run on December 12, 2026, in run 48998021533. It stopped early: see section 4. Running again.**

Microsoft's documentation leaves three questions open, and the design depends on the answers. Only a GitHub job can sign in as `idac-deploy`, so a new `enterprise` job in the **Drills** workflow asks Entra directly, in Dev. It deletes everything it makes.

| Drill | Passes if | Why it matters |
| --- | --- | --- |
| Register an application, naming `idac-deploy` as its owner as Terraform does. Wait until Entra shows that owner, then add its enterprise application without naming one, trying for up to a minute | `idac-deploy` is the only owner of both | Adding an owner to an enterprise application needs `Directory.Read.All`, which `idac-deploy` does not have. If it does not become the owner on its own, the build has to change |
| Make an application from the non-gallery template, as `service-desk-scim` will be | `idac-deploy` is the only owner of both halves | The same question for applications made from a template |
| Make an application from the gallery template for the Microsoft Entra SAML Toolkit, as `saml-demo` will be | The same | The same |
| Add a client secret to the first enterprise application | Entra refuses because of the tenant's rule from Phase 1 | Microsoft does not say whether the rule covers this tenant's own enterprise applications |
| Give `idac-deploy` access to that application, through a role the drill's application defines | Entra refuses | Giving access needs `AppRoleAssignment.ReadWrite.All`, which `idac-deploy` must never have. Until Phase 7, an administrator gives the test users access by hand |

The templates are Microsoft's: `8adf8e6e-67b2-4cf2-a259-e3dc5476c621` is the non-gallery template, named "Custom", and `229946b9-a9fb-45b8-9531-efa47453ac9e` is the Microsoft Entra SAML Toolkit. Their IDs are the same in every tenant.

## 2. Enterprise applications

⏳ **Not yet built.** Every managed application gets an enterprise application in each tenant. `idac-deploy` is its only owner, and **Assignment required** is on, so nobody can use the application until an administrator gives them access.

## 3. Applications made from templates

⏳ **Not yet built.** `saml-demo` comes from the gallery template and `service-desk-scim` from the non-gallery template. A template makes both halves at once.

## 4. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The drill's first run stopped at its first step. Entra refused, with HTTP 403, to let `idac-deploy` add an enterprise application for the application it had just registered. Nothing was left behind: the drill deleted that application | Not known yet. Either Entra had not yet recorded `idac-deploy` as the new application's owner, or `idac-deploy` may not add enterprise applications at all. The drill printed no reason code, and it stopped before trying the templates | The drill now waits until Entra shows the owner, tries again for a minute, prints Entra's reason, and carries on with the templates whatever happens |
