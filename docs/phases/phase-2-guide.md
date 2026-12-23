# Phase 2: what was built, and how to build it by hand

**Signed off on December 12, 2026.** Everything in Phase 2 is built and tested in all three tenants. Codex reviewed it in three rounds, and all five of its findings were fixed: see section 6.

Phase 2 gives each managed application an enterprise application in each tenant, closed until someone is given access, and adds two applications made from Microsoft's templates. Use this guide to review what was done, or to rebuild it without the scripts. It builds on [Phase 0](phase-0-guide.md) and [Phase 1](phase-1-guide.md), whose values are used here too.

An app registration defines an application. Its enterprise application, which Microsoft Graph calls a service principal, is that application's presence in one tenant. Users are given access to it, it appears in My Apps, and permissions, single sign-on, and provisioning attach to it in later phases.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [What Phase 2 found out first](#1-what-phase-2-found-out-first) | ✅ Answered |
| 2 | [Enterprise applications](#2-enterprise-applications) | ✅ All three tenants |
| 3 | [Applications made from templates](#3-applications-made-from-templates) | ✅ All three tenants |
| 4 | [A template run that stops early](#4-a-template-run-that-stops-early) | ✅ Dev |
| 5 | [The applications in each tenant](#5-the-applications-in-each-tenant) | ✅ |
| 6 | [Problems found, and how they were fixed](#6-problems-found-and-how-they-were-fixed) | Ongoing |
| 7 | [How to undo it](#7-how-to-undo-it) | Reference |

## Phase diagrams

**Outcome:** Each application has one enterprise application in each tenant, with access closed until an administrator assigns a user.

### Application definitions and their tenant presence

```text
Repeat separately in Dev, Test and Prod; each tenant has its own object IDs.

REGISTERED APP: service-desk

[Application file] --> [App registration from Phase 1]
                                      |
                                      | Phase 2 adds
                                      v
                          [Enterprise application]
                          (service principal)

TEMPLATE APPS: saml-demo and service-desk-scim

[Application file] --> [Microsoft gallery or non-gallery template]
                                      |
                                      v
                      +------------------------------------------+
                      | One template call creates both objects   |
                      |                                          |
                      | App registration                         |
                      |        | same client ID                  |
                      |        v                                 |
                      | Enterprise application                   |
                      +------------------------------------------+

Terraform manages one pair per app and preserves the template's settings.
idac-deploy is the only owner of both objects in each pair.
```

*Illustration caption: Show two creation routes ending in paired application objects inside each tenant. Give the two objects distinct object IDs, joined by their shared client ID.*

### Assignment is a separate access decision

```text
[Administrator] -- assigns a test user by hand --> [App's assigned users]
                                                            |
                                                            | checked by
                                                            v
[User seeking access] ----------------------> [Assignment required: Yes]
                                                            |
                                        +-------------------+-------------------+
                                        |                                       |
                                     assigned                              not assigned
                                        |                                       |
                                        v                                       v
                            [Assignment permits access]                 [Access refused]

Phase 2 configures this access gate; the pipeline does not assign users.
Working OIDC and SAML sign-in is added and tested in Phase 4.
```

*Illustration caption: Draw a human administrator maintaining the assignment list and a gate that checks it. Keep the assignment decision separate from the later sign-in implementation.*

## 1. What Phase 2 found out first

✅ **Answered on December 12, 2026, in run 49002134225.** An earlier run stopped at its first step: see section 6.

Microsoft's documentation leaves three questions open, and the design depends on the answers. Only a GitHub job can sign in as `idac-deploy`, so a new `enterprise` job in the **Drills** workflow asks Entra directly, in Dev. It deletes everything it makes.

| Question | Answer |
| --- | --- |
| Does `idac-deploy` own an enterprise application it adds, and both halves of an application it makes from a template? | **Yes**, for all three kinds, once Entra has recorded the new application's owner. So it needs no new permission |
| Does the tenant's rule against client secrets cover this tenant's own enterprise applications? | **Yes.** Entra refused the secret with `CredentialTypeNotAllowedAsPerAppPolicy` |
| Can `idac-deploy` give anyone access to an application it owns? | **Yes, unexpectedly.** Entra let it give an application a role on the drill's own application. Graph's permission table lists only `AppRoleAssignment.ReadWrite.All` for this, but Entra lets an owner do it. See section 6 |

After this run, the drill stopped trying to give access, because that question is answered. It now also removes what an earlier run left behind before it starts, and checks that each deletion really happened. Run 49003238090 removed the two applications an earlier run had left, and no run since has left anything. Since the repair in section 3, it also checks what each template sets.

| Drill | Passes if | Why it matters |
| --- | --- | --- |
| Register an application, naming `idac-deploy` as its owner as Terraform does. Wait until Entra shows that owner, then add its enterprise application without naming one, trying for up to a minute | `idac-deploy` is the only owner of both | Adding an owner to an enterprise application needs `Directory.Read.All`, which `idac-deploy` does not have. If it does not become the owner on its own, the build has to change |
| Make an application from the non-gallery template, as `service-desk-scim` will be | `idac-deploy` is the only owner of both halves | The same question for applications made from a template |
| Make an application from the gallery template for the Microsoft Entra SAML Toolkit, as `saml-demo` will be | The same | The same |
| Read back each template application's home page, sign-in addresses, and token version, and its enterprise application's tags | They match `templates.json` | Terraform writes these values when it makes an application from a template, so they must be the template's own (section 3) |
| Add a client secret to the first enterprise application | Entra refuses because of the tenant's rule from Phase 1 | Microsoft does not say whether the rule covers this tenant's own enterprise applications |
| Delete everything it made, and anything an earlier run left that `idac-deploy` owns | Nothing is still there, and nothing went unchecked | A leftover would otherwise go unnoticed until someone looked |

The templates are Microsoft's: `8adf8e6e-67b2-4cf2-a259-e3dc5476c621` is the non-gallery template, named "Custom", and `229946b9-a9fb-45b8-9531-efa47453ac9e` is the Microsoft Entra SAML Toolkit. Their IDs are the same in every tenant.

## 2. Enterprise applications

✅ **Released to all three tenants on December 12, 2026,** in run 49013263792. Every release since has verified it.

**What exists:** every application file has an enterprise application in each tenant, made and kept in line by Terraform:

| Setting | Value | Why |
| --- | --- | --- |
| **Owners** | `idac-deploy` only | An owner can act as the application, so no person owns it |
| **Assignment required?** | Yes | Nobody can sign in until they are given access. Until Phase 7, an administrator gives the test users access by hand |
| **Notes** | `idac:` followed by the key | Like the application's note |
| **Tags** | `WindowsAzureActiveDirectoryIntegratedApp`, which lists it under **Enterprise applications** | One made from a template keeps the template's own tags, which include this one (section 3) |

Every release's verify step checks that each application has exactly one enterprise application, owned by `idac-deploy` alone, listed under **Enterprise applications**, with assignment required and no secret or certificate. It also prints each application's IDs in that tenant, which differ from tenant to tenant.

**By hand,** for `service-desk` in one tenant, as an administrator signed in with `az login`:

```powershell
$sp = az ad sp create --id <client ID of service-desk> --query id -o tsv
'{"appRoleAssignmentRequired":true,"notes":"idac:service-desk","tags":["WindowsAzureActiveDirectoryIntegratedApp"]}' | Set-Content -Encoding ascii sp.json
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp" --headers "Content-Type=application/json" --body '@sp.json'
```

Then make `idac-deploy` its only owner with the enterprise application commands in the [takeover runbook](../runbooks/import-an-application.md#commands). An enterprise application that Terraform does not record makes the next release fail in its deploy step. The [interrupted release runbook](../runbooks/interrupted-release.md#an-enterprise-application-already-exists) shows how to hand it to the pipeline. In the admin center, the same settings are under **Enterprise applications** > the application > **Properties** and **Owners**, but the owner list there offers only people.

**Check:** in the admin center, **Enterprise applications** lists each application. Under **Properties**, **Assignment required?** is **Yes**. Under **Owners**, the only owner is `idac-deploy`.

## 3. Applications made from templates

✅ **Released to all three tenants on December 12, 2026,** in run 49013263792, and repaired in run 49019569511: see section 6.

**What exists:** two more applications in each tenant, each made from one of Microsoft's templates, which makes the application and its enterprise application together:

| Key | Template | Used in |
| --- | --- | --- |
| `saml-demo` | Microsoft Entra SAML Toolkit, from the gallery: `229946b9-a9fb-45b8-9531-efa47453ac9e` | Phase 4, for SAML sign-in |
| `service-desk-scim` | Custom, the non-gallery template: `8adf8e6e-67b2-4cf2-a259-e3dc5476c621` | Phase 5, for provisioning; then Phases 7 and 9 |

A gallery application's file names its template in `templateId`. A non-gallery application always uses the Custom template, so its file has no `templateId`, and CI refuses one there or on a registered application. Terraform makes the pair from the template, then gives the application its name, note, description, and owner, and takes over the enterprise application the template made.

A template also sets things of its own. Entra recorded these on every application the drills made from the two templates in Dev:

| Setting | SAML Toolkit | Custom |
| --- | --- | --- |
| Home page | `https://samltoolkit.azurewebsites.net/SAML/Consume?metadata=samltoolkit\|ISV9.2\|primary\|z` | `https://account.activedirectory.windowsazure.com:444/applications/default.aspx?metadata=customappsso\|ISV9.1\|primary\|z` |
| Sign-in address | `https://samltoolkit.azurewebsites.net/SAML/Consume` | None |
| Token version | 2 | 2 |
| Enterprise application's tags | `WindowsAzureActiveDirectoryIntegratedApp` | `WindowsAzureActiveDirectoryCustomSingleSignOnApplication` and `WindowsAzureActiveDirectoryIntegratedApp` |
| Roles | `msiam_access` | `User` and `msiam_access` |
| Delegated scope | `user_impersonation` | `user_impersonation` |

Right after the template makes the pair, Terraform writes the application's home page, sign-in addresses, and token version, and the enterprise application's tags, whatever the file says. So [`templates.json`](../../terraform/modules/application/templates.json) records the first four rows for each template, and Terraform writes those values back. CI refuses an application whose template is not recorded there, and the enterprise drill checks that each template still sets what the file records. Terraform leaves the roles and the scope as the template made them, because no file describes them yet; without that, it would remove them.

Terraform first gives the application a temporary name, `TERRAFORM_INSTANTIATE_` followed by a random ID, and the template writes that name into the descriptions of its `user_impersonation` scope, such as "Access TERRAFORM_INSTANTIATE_…". Nothing in this project uses the scope, so the descriptions are left as they are: removing the scope is not possible while the pair is made, and rewriting it would mean managing a scope whose ID differs in each tenant.

The provider also writes an empty relay state on each enterprise application it takes over, where the template left none. Both mean the same: Entra sends no relay state.

Later phases manage sign-in: Phase 4 sets `saml-demo`'s sign-in addresses. Until then, CI refuses `redirectUris` on an application made from a template, because Terraform gives it the template's own.

**By hand,** for `saml-demo` in one tenant:

```powershell
'{"displayName":"saml-demo"}' | Set-Content -Encoding ascii name.json
az rest --method POST --uri "https://graph.microsoft.com/v1.0/applicationTemplates/229946b9-a9fb-45b8-9531-efa47453ac9e/instantiate" --headers "Content-Type=application/json" --body '@name.json' --query "{application:application.id, enterprise:servicePrincipal.id}"
```

Then, with the two IDs it prints:

1. Set the application's note and description as in section 1 of the [Phase 1 guide](phase-1-guide.md#1-what-the-pipeline-manages-in-an-application).
2. Set the enterprise application's settings as in section 2 above, but leave out `tags`: the template set its own. By hand, nothing clears the template's settings, so they need no other step.
3. Make `idac-deploy` the only owner of both the application and its enterprise application, with the two sets of commands in the [takeover runbook](../runbooks/import-an-application.md#commands). The template made you the owner of both. Check both owner lists before handing the pair to the pipeline. For `service-desk-scim`, use the Custom template's ID. In the admin center, the same is **Enterprise applications** > **New application**: search for **Microsoft Entra SAML Toolkit**, or select **Create your own application** and choose **Integrate any other application you don't find in the gallery (Non-gallery)**.

An application made by hand is not in Terraform's records, so the next release stops instead of making a second one. The [takeover runbook](../runbooks/import-an-application.md) explains how to hand it to the pipeline.

**Check:** as in section 2, for both applications. Then check that the template's settings are still there:

```powershell
az rest --method GET --uri "https://graph.microsoft.com/v1.0/applications/<application ID>?`$select=applicationTemplateId,web,api" --query "{template:applicationTemplateId, homePage:web.homePageUrl, signIn:web.redirectUris, tokenVersion:api.requestedAccessTokenVersion}"
az rest --method GET --uri "https://graph.microsoft.com/v1.0/servicePrincipals/<enterprise application ID>?`$select=tags" --query tags
```

The values must match the table above. In the admin center, **App registrations** > the application > **Branding & properties** shows the home page, and **Authentication** shows the sign-in address.

## 4. A template run that stops early

✅ **Run in Dev on December 12, 2026,** in runs 49013726899 and 49020411844. Both times the plan refused to make another application while the pair was there, and the drill then removed it.

**What exists:** Terraform first makes an application from a template under a temporary name that starts with `TERRAFORM_INSTANTIATE_`, then renames it. If a run stops in between, the pair is left under that name. The duplicate check then refuses to make any new application in that tenant, because it cannot tell which file the pair was for. An administrator removes the pair as the [runbook](../runbooks/interrupted-release.md#a-half-made-application-from-a-template) describes, and the next release makes the application from the start. So an interrupted run leads to one application, not two.

**The drill:** the interrupted-run drill now also makes such a pair as `idac-deploy`, named `TERRAFORM_INSTANTIATE_drill-` followed by eight random characters. It plans a new application from a template, which must be refused, then deletes the pair.

## 5. The applications in each tenant

✅ **Recorded on December 12, 2026,** from the verify step of release 49019569511. The [architecture](../architecture.md#applications-in-each-tenant) shows how each file becomes an app registration and an enterprise application in every tenant.

Each file gives each tenant objects of its own, with IDs of their own. The IDs are not secret: every release prints them.

| Application | Tenant | Application object ID | Client ID | Enterprise application object ID |
| --- | --- | --- | --- | --- |
| `service-desk` | Dev | `393faec5-110b-44ff-98a5-f11880ca9d09` | `7243425b-f1c1-4f02-a861-cbc4ee81debc` | `646ac1d4-eb55-4636-b560-b527b91add55` |
| `service-desk` | Test | `2a4d1c92-dbd0-4fe5-82cf-1be9fa6fc6e9` | `e5971580-1e98-4a14-b86b-e798837d952b` | `222e8bf3-8e10-4d02-a58d-482328b1b4ec` |
| `service-desk` | Prod | `9713efcb-2ea7-43f5-9c60-e7b3d9d8242d` | `3a42a93a-eaca-4a1d-9a12-f52fc00dc6da` | `602b0df0-6671-4bf4-8f5f-8d6ae81079fc` |
| `saml-demo` | Dev | `4f3d02d6-2ec6-4829-8ecf-9037949f1615` | `d1331a52-5b87-4692-b2c6-95827aad8419` | `c2552138-2ad8-4d22-b112-c8dff8238efd` |
| `saml-demo` | Test | `4731c95c-9d03-47de-8bb5-97283c23e762` | `9b994bf3-9be1-40ff-a62a-1b9c9bab8f0f` | `fbe937ff-f0c4-42e6-97cc-216d8794f395` |
| `saml-demo` | Prod | `54f1781a-370f-426a-a303-323a550245b5` | `94898c16-db59-42be-845e-286314ec481a` | `bfb6b539-0cac-4bbd-850c-c2bdab04d749` |
| `service-desk-scim` | Dev | `e022d032-d1b3-45c9-b9c3-74973dee2f5c` | `3de32dfb-5fbf-4545-ba17-4756ce5dc0b5` | `8510bd50-d2fd-4ed9-b2f2-760c051a4cc8` |
| `service-desk-scim` | Test | `89ecf79a-f3a2-40ea-84fd-c26e0d124598` | `582def28-85fc-4369-9887-ec8e9f7671d6` | `3587b1ff-e269-41ff-9854-940075a7f39d` |
| `service-desk-scim` | Prod | `27b99f06-88f3-4ebb-8db4-f8472af1e154` | `cc94f6ae-f1fe-43b4-a44f-17e3f3aa666f` | `8af9f371-141c-4eef-a81c-c64a729a27f5` |

**A second run creates nothing new.** Release 49020654193, started by hand after the repair, planned all three tenants and found nothing to change. It skipped every deploy step, including Prod's, and verify passed in each tenant.

**Check:** in a tenant, signed in with `az login`:

```powershell
az ad app list --all --query "[?starts_with(notes || '', 'idac:')].{name:displayName, application:id, client:appId}" -o table
az ad sp list --filter "tags/any(t:t eq 'WindowsAzureActiveDirectoryIntegratedApp')" --query "[?starts_with(notes || '', 'idac:')].{name:displayName, enterprise:id, client:appId}" -o table
```

Each key must appear once in each list, with the IDs in the table. In the admin center, **Enterprise applications** > the application > **Properties** shows its **Application ID**, which is the client ID, and its **Object ID**.

## 6. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The drill's first run stopped at its first step. Entra refused, with HTTP 403, to let `idac-deploy` add an enterprise application for the application it had just registered | Entra had not yet recorded `idac-deploy` as the new application's owner: the next run, which waited, succeeded | The drill now waits until Entra shows the owner, tries again for a minute, prints Entra's reason, and carries on with the templates whatever happens |
| The drill said it had removed everything, but two of its applications were still in Dev: one from each run | Just after an application is made, Entra can answer "not found" to a request to delete it, before it has recorded the application everywhere. The drill took that answer to mean the application was gone. The two had no enterprise application, secret, or permission | The drill now counts "not found" only when it is seen again after a wait, and at its start removes what an earlier run left behind, if `idac-deploy` owns it |
| Before release, a template application would have failed every release after its first | A template sets roles, a scope, and sign-in addresses that the file does not mention. The drill's deleted applications showed them, and the provider's source showed that Terraform would try to remove them at every later plan. So verify would have found changes left | Applications made from a template have a Terraform resource of their own, which ignores those settings. `service-desk` keeps its resource, which only gains a `[0]` at the end of its address; a `moved` block tells Terraform it is the same application. The next row corrects part of this fix |
| The first release cleared much of what the templates had set, in all three tenants: the home page, `saml-demo`'s sign-in address, and token version 2 on each application, and the tags on each enterprise application. So neither appeared in the admin center's usual list of **Enterprise applications**. Who could sign in did not change: assignment was still required, and the only owner was still the pipeline | Right after a template makes the pair, the provider writes the application's home page, sign-in addresses, and token version, and the enterprise application's tags, from the file. The file had none, so it cleared them. The reading of the provider's source in the row above missed this. Verify did not notice, because Terraform had been told to ignore those settings | [`templates.json`](../../terraform/modules/application/templates.json) records what each template sets, and Terraform writes those values back. Prod's deploy had already been approved when the fault was found, so release 49019569511 repaired all three tenants, as an update in place with Prod's approval. Verify now also checks that each enterprise application is listed under **Enterprise applications**, and the enterprise drill checks that each template still sets what the file records |
| `idac-deploy` can give anyone access to an application it owns | Entra lets an owner give an application's roles to users, groups, and applications. Graph's permission table does not say so | It cannot reach Microsoft Graph or any application it does not own, so this adds nothing beyond what an owner can already do. The pipeline never does it. Until Phase 7, an administrator gives the test users access by hand; Phase 7 moves access to access packages, and Phase 8's scan reports access given any other way |
| Codex: the enterprise drill still passed when it could not delete what it made | It printed what was left, but did not count it | The drill now ends with a result that fails if anything it made, or an earlier run left, is still there or could not be checked |
| Codex: when Graph asked for a long wait, the drill asked again ten seconds later | The sign-in code follows Microsoft's `Retry-After` for up to 30 seconds, then hands the refusal back. The drill's loops, which wait for Entra to catch up, did not tell the two apart | Those loops stop at a refusal for throttling, and that step fails |
| Codex: no recovery for an enterprise application that a run made but did not record | If a run stops just after making `service-desk`'s enterprise application, the next release tries to make it again and the provider refuses | The [runbook](../runbooks/interrupted-release.md#an-enterprise-application-already-exists) covers it. Naming the already recorded application in `adoptObjectId` lets Terraform take the enterprise application over. A read-only plan in Dev showed that this imports nothing |
| Codex: following section 7 would have left broken references and failing tests | It named the resource and verify, but not the outputs, tests, and sample files that refer to them | Step 3 lists everything to change, and requires the checks to pass |
| Codex: the by-hand steps for an application from a template never handed the application itself to `idac-deploy` | Only the enterprise application's owner was mentioned | Section 3 makes `idac-deploy` the only owner of both halves |
| The runbooks' table commands hid the object IDs they were meant to show | The Azure CLI leaves out a table column named `id` | The columns are named `objectId`, and the commands were run against Prod |

## 7. How to undo it

The pipeline never deletes an application or an enterprise application: it refuses a plan that would, and retiring an application comes in Phase 9. So Phase 2 is undone by hand, in this order, so that no release plans a deletion on the way:

1. Make sure no release or drill is running. Then, in **Actions**, open the **Release** and **Drills** workflows, and choose **...** > **Disable workflow** on each.
2. In each tenant, make Terraform forget the objects. Nothing in Entra changes. Signed in to that tenant:

   ```powershell
   Push-Location <repository folder>\terraform\stacks\deploy
   $env:ARM_USE_CLI = 'true'
   terraform init -reconfigure "-backend-config=storage_account_name=<storage account>" "-backend-config=tenant_id=<tenant ID>"
   terraform state rm 'module.application[\"saml-demo\"]' 'module.application[\"service-desk-scim\"]' 'module.application[\"service-desk\"].azuread_service_principal.this'
   Pop-Location
   ```

   The backslashes before the quotes are needed in Windows PowerShell 5.1.
3. Through a pull request:
   - delete `applications/saml-demo.json` and `applications/service-desk-scim.json`;
   - remove the `azuread_service_principal` resource, the module's `service_principal_object_id` output, its field in the deploy stack's output, and verify's checks on enterprise applications;
   - update the Terraform and Python tests, and their sample files, to describe what remains;
   - keep the `[0]` at the end of `service-desk`'s address and its `moved` block, so that its application is not touched.

   Run the checks and tests, and merge only once the required `ci` check passes.
4. In each tenant, delete the objects, each enterprise application before its application. The IDs are in section 5:

   ```powershell
   az ad sp delete --id <enterprise application object ID>
   az ad app delete --id <application object ID>   # saml-demo and service-desk-scim only
   ```

   Deleted objects can be restored for 30 days.
5. Turn the workflows back on, and run the **Release** workflow. It must find nothing to change in any tenant.
