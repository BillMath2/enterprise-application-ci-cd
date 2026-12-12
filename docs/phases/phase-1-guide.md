# Phase 1: what was built, and how to build it by hand

**In progress.** Sections marked ⏳ are not finished yet.

Phase 1 makes applications from reviewed files, and makes Entra itself refuse what the files never allow. Use this guide to review what was done, or to rebuild it without the scripts. It builds on [Phase 0](phase-0-guide.md), whose [values](phase-0-guide.md#values-used-below) (tenant IDs, storage accounts) are used here too. For every identity and permission, see [Architecture](../architecture.md).

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What the pipeline manages in an application](#1-what-the-pipeline-manages-in-an-application) | ✅ Built |
| 2 | [Checks on every pull request](#2-checks-on-every-pull-request) | ✅ Built |
| 3 | [Taking over an existing application](#3-taking-over-an-existing-application) | ✅ Built |
| 4 | [Entra refuses new client secrets](#4-entra-refuses-new-client-secrets) | ⏳ Built, not yet set in the tenants |
| 5 | [Drills: what idac-deploy cannot do](#5-drills-what-idac-deploy-cannot-do) | ⏳ Built, not yet run |
| 6 | [The first approved edit, and a queue behind it](#6-the-first-approved-edit-and-a-queue-behind-it) | ⏳ Not yet done |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | Ongoing |
| 8 | [How to undo it](#8-how-to-undo-it) | Reference |

## 1. What the pipeline manages in an application

**What exists:** each file in `applications/` describes one application in all three tenants. Terraform makes each tenant's app registration match it.

| In the file | In Entra | Notes |
| --- | --- | --- |
| `key` | **Display name**, and **Internal notes** set to `idac:<key>` | The note is how the pipeline finds the application again. Names are not unique in Entra |
| `purpose` | **Description** | |
| Nothing | **Supported account types**: this organization only | Always. The file has no setting for it |
| Nothing | **Owners**: `idac-deploy` only | From `deployObjectId` in the environment file |
| `environments.<tenant>.redirectUris` | **Authentication** > **Web** > **Redirect URIs**, in that tenant only | Checked as described in section 2 |
| `environments.<tenant>.adoptObjectId` | Take over that existing application instead of making one | See section 3 |
| `lifecycle` and `createdFrom` | Only `active` files with `registration` become app registrations | Enterprise applications come in Phase 2, retirement in Phase 9 |
| `businessOwner` and `technicalOwner` | Nothing | Teams, recorded in the file. Never Entra owners, because an owner can add a secret and sign in as the application |
| `graphPermissions`, `roles`, and `signOn` | Nothing yet | Refused until Phase 3 or 4 applies them, so a file never promises what the tenant will not have |

There is no field for a secret or certificate, so a file cannot ask for one.

**Why:** the file is the one record of what should exist. Anything the pipeline manages that differs from the file is changed back at the next release, after review.

**By hand,** for one tenant. Section 11 of the Phase 0 guide shows how to register the application, set its note, and make `idac-deploy` its only owner. Then:

1. Set its description to the file's `purpose`:

   ```powershell
   '{"description":"<purpose>"}' | Set-Content -Encoding ascii description.json
   az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/<object ID>" --headers "Content-Type=application/json" --body '@description.json'
   ```

2. Add each redirect address for this tenant: **Authentication** > **Add a platform** > **Web**, enter the address, and leave both token boxes cleared. Or:

   ```powershell
   az ad app update --id <object ID> --web-redirect-uris <address> <another address>
   ```

**Check:** in each tenant, the application's name, note, description, owners, and redirect addresses match its file, and it has no secrets or certificates. Every release's verify step checks the owners, secrets, certificates, outside trusts, and account types, and that nothing is left to change.

## 2. Checks on every pull request

**What exists:** the `ci` check refuses a file that breaks any of these rules. Each rule has a test that breaks it on purpose.

| Rule | Why |
| --- | --- |
| A redirect address uses `https`. `http` is allowed only for `localhost` or `127.0.0.1`, and only in Dev | A sign-in sent over plain `http` can be read on the way |
| It has no `*` wildcard, no user name or password, and no `#` fragment | Entra discourages wildcards, and the others have no place in a sign-in address |
| It is at most 256 characters, uses plain characters with no spaces, and has none of `! $ ' ( ) , ;` | Entra refuses these. [Redirect address limits](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url) |
| It is not in another tenant's domain. An address under `dev.barndogcorp.com` belongs to Dev, under `test.barndogcorp.com` to Test, and anywhere else under `barndogcorp.com` to Prod | A Prod application must never send sign-ins to a Dev address, or the other way round |
| No address is used twice, by any application in any tenant | Whoever receives a sign-in at a shared address could use it for the other application |
| A key matches its file name, and does not start with `idac-` or `drill-` | Those names belong to the pipeline's own identities and to the drills |
| No two environment files share a tenant ID, domain, client ID, or `deployObjectId` | Each identity exists in one tenant only, so a copied ID means a file is wrong |
| Each domain belongs to its tenant ID | Checked by asking Microsoft, as in Phase 0 |
| An application never asks for `graphPermissions`, `roles`, or `signOn` yet | Nothing applies them until Phase 3 or 4 |

**By hand:** run the same checks on your computer, from the repository folder:

```powershell
$env:PYTHONPATH = 'src'
python -m entra_iac validate
```

Or read each changed file against the table above.

**Check:** a pull request that breaks a rule shows a failed `ci` check, with a line such as `FAIL  applications/service-desk.json: prod redirect https://service-desk.dev.barndogcorp.com/signin-oidc is in the dev domain`.

## 3. Taking over an existing application

**What exists:** a manifest can take over an application that already exists, instead of making a new one. An administrator prepares the application first; the [runbook](../runbooks/import-an-application.md) gives every step, in the admin center and from the command line.

**Why:** `idac-deploy` can change only applications it owns, and an owner can act as the application. So a person decides what the pipeline takes over, and nothing else is taken by mistake.

The plan, signed in as `idac-read`, refuses to take over an application unless:

- its note is `idac:` followed by the key, and `idac-deploy` is its only owner;
- it has no secret, certificate, or outside trust;
- if it has an enterprise application, `idac-deploy` is that one's only owner too, and it has no secret or certificate;
- it is not on the protected list.

**By hand:** follow the [runbook](../runbooks/import-an-application.md).

**Check:** the plan for that tenant says `adopt`, not `create`. After the release, the application has the same object ID as before.

## 4. Entra refuses new client secrets

⏳ **Built, not yet set in the tenants.**

**What it will be:** each tenant's own rule for applications, its default app management policy, with three restrictions. Each is set the same way for applications and for enterprise applications, as the admin center expects:

| Restriction | Admin center name | Value |
| --- | --- | --- |
| `passwordAddition` and `symmetricKeyAddition` | **Block password addition** | On |
| `asymmetricKeyLifetime` | **Restrict max certificate lifetime** | 365 days |

They apply to applications made after December 10, 2026. Everything the pipeline owns, including `idac-read`, `idac-deploy`, and `service-desk`, was made on December 11. Prod's earlier applications, made on December 1, are left as they are: none has a secret, and the sync application renews its own certificate.

**Why:** the pipeline's checks stop a secret in a file, but not someone with access to the tenant. This rule is enforced by Entra, so it holds even for an administrator, or if CI were bypassed. It does not cover federated credentials, which is why ownership still matters. Microsoft lists app management policies as available without extra licences. [App management policies](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-app-management-policies), [Workload ID features](https://learn.microsoft.com/en-us/entra/workload-id/workload-identities-faqs)

Microsoft has already set one rule in each tenant, which refuses identifier URIs without a unique tenant identifier. This change leaves it as it is.

## 5. Drills: what idac-deploy cannot do

⏳ **Built, not yet run.** The **Drills** workflow gains a `credentials` job, and the interrupted-run drill gains one case.

| Drill | Signs in as | Passes if |
| --- | --- | --- |
| Change `idac-read`'s application | `idac-deploy` | Entra refuses. It sends the note the application already has, so even success would change nothing |
| Add a secret to `idac-read` | `idac-deploy` | Entra refuses |
| Add a secret to `idac-deploy` itself | `idac-deploy` | Entra refuses |
| Make `idac-read` trust an outside identity | `idac-deploy` | Entra refuses. The trust names an issuer that cannot exist |
| Add a secret to the drill's own application, which `idac-deploy` owns | `idac-deploy` | Entra refuses because of the rule in section 4, and the application has no secret afterwards |
| Take over `idac-read`'s application | `idac-read` | The plan refuses, because `idac-deploy` does not own it |

If Entra ever allowed one of these, the drill would undo it at once, never print the secret, and fail. A secret it made would also stop working within the hour.

## 6. The first approved edit, and a queue behind it

⏳ **Not yet done.** `service-desk` gains one redirect address in each tenant, under that tenant's own domain:

| Tenant | Redirect address |
| --- | --- |
| Dev | `https://service-desk.dev.barndogcorp.com/signin-oidc` |
| Test | `https://service-desk.test.barndogcorp.com/signin-oidc` |
| Prod | `https://service-desk.barndogcorp.com/signin-oidc` |

Nothing answers at these addresses yet. The sample web app that will use them comes in Phase 3. No DNS record points to them, so nobody else can receive a sign-in there.

While Prod waits for approval, two more releases are started. They must wait their turn, run in order, and not be cancelled.

## 7. Problems found, and how they were fixed

None yet.

## 8. How to undo it

- **The redirect addresses:** revert the pull request that added them. The revert goes through the pipeline like any change.
- **The tenant rule:** in the admin center, open **Entra ID** > **Enterprise apps** > **Application policies**, and turn **Block password addition** and **Restrict max certificate lifetime** off. Until then, nobody can add a client secret to an application made after December 10, 2026, which is the point.
