# Phase 2: what was built, and how to build it by hand

**In progress.** Sections marked ⏳ are not finished yet.

Phase 2 gives each managed application an enterprise application in each tenant, closed until someone is given access, and adds two applications made from Microsoft's templates. Use this guide to review what was done, or to rebuild it without the scripts. It builds on [Phase 0](phase-0-guide.md) and [Phase 1](phase-1-guide.md), whose values are used here too.

An app registration defines an application. Its enterprise application, which Microsoft Graph calls a service principal, is that application's presence in one tenant. Users are given access to it, it appears in My Apps, and permissions, single sign-on, and provisioning attach to it in later phases.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 2 found out first](#1-what-phase-2-found-out-first) | ✅ Answered. ⏳ Clean-up fix not yet run |
| 2 | [Enterprise applications](#2-enterprise-applications) | ⏳ Built, not yet released |
| 3 | [Applications made from templates](#3-applications-made-from-templates) | ⏳ Built, not yet released |
| 4 | [A template run that stops early](#4-a-template-run-that-stops-early) | ⏳ Built, not yet run |
| 5 | [Problems found, and how they were fixed](#5-problems-found-and-how-they-were-fixed) | Ongoing |

## 1. What Phase 2 found out first

✅ **Answered on December 12, 2026, in run 49002134225.** An earlier run stopped at its first step: see section 5.

Microsoft's documentation leaves three questions open, and the design depends on the answers. Only a GitHub job can sign in as `idac-deploy`, so a new `enterprise` job in the **Drills** workflow asks Entra directly, in Dev. It deletes everything it makes.

| Question | Answer |
| --- | --- |
| Does `idac-deploy` own an enterprise application it adds, and both halves of an application it makes from a template? | **Yes**, for all three kinds, once Entra has recorded the new application's owner. So it needs no new permission |
| Does the tenant's rule against client secrets cover this tenant's own enterprise applications? | **Yes.** Entra refused the secret with `CredentialTypeNotAllowedAsPerAppPolicy` |
| Can `idac-deploy` give anyone access to an application it owns? | **Yes, unexpectedly.** Entra let it give an application a role on the drill's own application. Graph's permission table lists only `AppRoleAssignment.ReadWrite.All` for this, but Entra lets an owner do it. See section 5 |

After this run, the drill stopped trying to give access, because that question is answered. It now also removes what an earlier run left behind before it starts, and checks that each deletion really happened.

| Drill | Passes if | Why it matters |
| --- | --- | --- |
| Register an application, naming `idac-deploy` as its owner as Terraform does. Wait until Entra shows that owner, then add its enterprise application without naming one, trying for up to a minute | `idac-deploy` is the only owner of both | Adding an owner to an enterprise application needs `Directory.Read.All`, which `idac-deploy` does not have. If it does not become the owner on its own, the build has to change |
| Make an application from the non-gallery template, as `service-desk-scim` will be | `idac-deploy` is the only owner of both halves | The same question for applications made from a template |
| Make an application from the gallery template for the Microsoft Entra SAML Toolkit, as `saml-demo` will be | The same | The same |
| Add a client secret to the first enterprise application | Entra refuses because of the tenant's rule from Phase 1 | Microsoft does not say whether the rule covers this tenant's own enterprise applications |

The templates are Microsoft's: `8adf8e6e-67b2-4cf2-a259-e3dc5476c621` is the non-gallery template, named "Custom", and `229946b9-a9fb-45b8-9531-efa47453ac9e` is the Microsoft Entra SAML Toolkit. Their IDs are the same in every tenant.

## 2. Enterprise applications

⏳ **Built, not yet released.**

**What it will be:** every application file gets an enterprise application in each tenant, made and kept in line by Terraform:

| Setting | Value | Why |
| --- | --- | --- |
| **Owners** | `idac-deploy` only | An owner can act as the application, so no person owns it |
| **Assignment required?** | Yes | Nobody can sign in until they are given access. Until Phase 7, an administrator gives the test users access by hand |
| **Notes** | `idac:` followed by the key | Like the application's note |
| Listed under **Enterprise applications** | Yes, for a registered application | A template sets this itself |

Every release's verify step checks that each application has exactly one enterprise application, owned by `idac-deploy` alone, with assignment required and no secret or certificate. It also prints each application's IDs in that tenant, which differ from tenant to tenant.

**By hand,** for `service-desk` in one tenant, as an administrator signed in with `az login`:

```powershell
$sp = az ad sp create --id <client ID of service-desk> --query id -o tsv
'{"appRoleAssignmentRequired":true,"notes":"idac:service-desk","tags":["WindowsAzureActiveDirectoryIntegratedApp"]}' | Set-Content -Encoding ascii sp.json
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp" --headers "Content-Type=application/json" --body '@sp.json'
```

Then make `idac-deploy` its only owner with the enterprise application commands in the [takeover runbook](../runbooks/import-an-application.md#commands). In the admin center, the same settings are under **Enterprise applications** > the application > **Properties** and **Owners**, but the owner list there offers only people.

**Check:** in the admin center, **Enterprise applications** lists each application. Under **Properties**, **Assignment required?** is **Yes**. Under **Owners**, the only owner is `idac-deploy`.

## 3. Applications made from templates

⏳ **Built, not yet released.**

**What it will be:** two more applications in each tenant, each made from one of Microsoft's templates, which makes the application and its enterprise application together:

| Key | Template | Used in |
| --- | --- | --- |
| `saml-demo` | Microsoft Entra SAML Toolkit, from the gallery: `229946b9-a9fb-45b8-9531-efa47453ac9e` | Phase 4, for SAML sign-in |
| `service-desk-scim` | Custom, the non-gallery template: `8adf8e6e-67b2-4cf2-a259-e3dc5476c621` | Phase 5, for provisioning; then Phases 7 and 9 |

A gallery application's file names its template in `templateId`. A non-gallery application always uses the Custom template, so its file has no `templateId`, and CI refuses one there or on a registered application. Terraform makes the pair from the template, then gives the application its name, note, description, and owner, and takes over the enterprise application the template made.

A template also sets things of its own: roles for the people given access, a delegated scope named `user_impersonation`, and a home page and sign-in address. The SAML Toolkit's sign-in address, for example, is `https://samltoolkit.azurewebsites.net/SAML/Consume`. Terraform leaves these as the template made them. Later phases manage them with resources of their own: Phase 4 sets `saml-demo`'s sign-in addresses. Until then, CI refuses `redirectUris` on an application made from a template, because Terraform would not apply them.

**By hand,** for `saml-demo` in one tenant:

```powershell
'{"displayName":"saml-demo"}' | Set-Content -Encoding ascii name.json
az rest --method POST --uri "https://graph.microsoft.com/v1.0/applicationTemplates/229946b9-a9fb-45b8-9531-efa47453ac9e/instantiate" --headers "Content-Type=application/json" --body '@name.json' --query "{application:application.id, enterprise:servicePrincipal.id}"
```

Then, with the two IDs it prints, set the application's note and description as in section 1 of the [Phase 1 guide](phase-1-guide.md#1-what-the-pipeline-manages-in-an-application), and the enterprise application's settings as in section 2 above. For `service-desk-scim`, use the Custom template's ID. In the admin center, the same is **Enterprise applications** > **New application**: search for **Microsoft Entra SAML Toolkit**, or select **Create your own application** and choose **Integrate any other application you don't find in the gallery (Non-gallery)**.

An application made by hand is not in Terraform's records, so the next release stops instead of making a second one. The [takeover runbook](../runbooks/import-an-application.md) explains how to hand it to the pipeline.

**Check:** as in section 2, for both applications. **Enterprise applications** > the application > **Overview** shows the template it came from.

## 4. A template run that stops early

⏳ **Built, not yet run.**

**What exists:** Terraform first makes an application from a template under a temporary name that starts with `TERRAFORM_INSTANTIATE_`, then renames it. If a run stops in between, the pair is left under that name. The duplicate check then refuses to make any new application in that tenant, because it cannot tell which file the pair was for. An administrator removes the pair as the [runbook](../runbooks/interrupted-release.md#a-half-made-application-from-a-template) describes, and the next release makes the application from the start. So an interrupted run leads to one application, not two.

**The drill:** the interrupted-run drill now also makes such a pair as `idac-deploy`, named `TERRAFORM_INSTANTIATE_drill-` followed by a few letters. It plans a new application from a template, which must be refused, then deletes the pair.

## 5. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The drill's first run stopped at its first step. Entra refused, with HTTP 403, to let `idac-deploy` add an enterprise application for the application it had just registered | Entra had not yet recorded `idac-deploy` as the new application's owner: the next run, which waited, succeeded | The drill now waits until Entra shows the owner, tries again for a minute, prints Entra's reason, and carries on with the templates whatever happens |
| The drill said it had removed everything, but two of its applications were still in Dev: one from each run | Just after an application is made, Entra can answer "not found" to a request to delete it, before it has recorded the application everywhere. The drill took that answer to mean the application was gone. The two had no enterprise application, secret, or permission | The drill now counts "not found" only when it is seen again after a wait, and at its start removes what an earlier run left behind, if `idac-deploy` owns it |
| Before release, a template application would have failed every release after its first | A template sets roles, a scope, and sign-in addresses that the file does not mention. The drill's deleted applications showed them, and the provider's source showed that Terraform would leave them in place when making the application, then try to remove them at every later plan. So verify would have found changes left | Applications made from a template have a Terraform resource of their own that leaves those settings alone. `service-desk` keeps its resource, which only gains a `[0]` at the end of its address; a `moved` block tells Terraform it is the same application |
| `idac-deploy` can give anyone access to an application it owns | Entra lets an owner give an application's roles to users, groups, and applications. Graph's permission table does not say so | It cannot reach Microsoft Graph or any application it does not own, so this adds nothing beyond what an owner can already do. The pipeline never does it. Until Phase 7, an administrator gives the test users access by hand; Phase 7 moves access to access packages, and Phase 8's scan reports access given any other way |
