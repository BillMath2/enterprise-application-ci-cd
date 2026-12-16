# Phase 5: what was built, and how to build it by hand

**In progress.** This guide records each part as it is built and released.

Phase 5 makes Entra create, update, disable, and delete accounts in the sample app, over SCIM 2.0. `service-desk-scim` is the application that does it, because Microsoft does not support provisioning for an ordinary app registration such as `service-desk`. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 4](phase-4-guide.md) guides, whose values are used here too.

Commands are for PowerShell. Replace anything in `<angle brackets>`. `<address>` is a tenant's sample app, from `checks/service-desk/addresses.json`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 5 found out first](#1-what-phase-5-found-out-first) | ✅ Answered for setup; users flowing is proven later |
| 2 | [The endpoint](#2-the-endpoint) | ✅ Deployed in all three tenants; closed until a tenant is connected |
| 3 | [Where accounts are kept](#3-where-accounts-are-kept) | ✅ Set up in all three tenants |
| 4 | [How Entra signs in to it](#4-how-entra-signs-in-to-it) | ⏳ Built and tested; not connected |
| 5 | [Problems found, and how they were fixed](#5-problems-found-and-how-they-were-fixed) | Ongoing |

**Decisions made with the engineer:**
- **No new licenses** (December 15, 2026). Dev and Test stay on Entra ID Free. The phase is accepted only when provisioning works there end to end.
- **One secret per tenant, held only by Entra** (December 16, 2026). The first decision was no stored secret at all, through workload identity federation. Entra turned out not to offer that for a custom application: see [section 1](#1-what-phase-5-found-out-first).

## 1. What Phase 5 found out first

✅ **Checked on December 15 and 16, 2026,** as an administrator in Dev, with temporary non-gallery applications. No user data went anywhere: the first had nobody assigned and an endpoint whose name could not resolve, and the second had no provisioning job.

| Question | Answer |
| --- | --- |
| Does Free allow a provisioning job for a custom application? | **Yes.** Entra created, configured, started, and paused one without a license refusal. Whether users flow is proven once the endpoint is connected |
| Which template does a non-gallery application use? | `scim`, the default of the four offered |
| Does Entra refuse to start a job whose connection test failed? | **No.** It started one whose test had just failed, so the pipeline has to enforce that order |
| What does the template provision? | Users and groups. Groups have to be turned off |
| Can the saved settings be read back? | **Yes,** with the secret's value hidden, so verify can compare the rest |
| Can Entra connect with no stored secret? | **No.** Microsoft's guide says workload identity federation is supported for non-gallery applications, but the form in the admin center offers only **Bearer authentication** and **OAuth2 client credentials grant**. Graph agrees: the template's `SupportedAuthenticationTypes` lists those two |
| Does saving one setting keep the others? | **No.** Each save replaces them all. Saving only the scope removed the address, the client identifier, and the secret |

## 2. The endpoint

✅ **Deployed in all three tenants on December 15, 2026.** It answers `404` until a tenant is connected. It is in `samples/service-desk/scim.py`:

| Address | What it does |
| --- | --- |
| `GET /scim` | Says whether a connection is set, and how many accounts are active and disabled. It needs no token and names nobody |
| `GET /scim/Users` | Finds accounts by `userName`, `externalId`, `id`, or work email, or lists them in pages |
| `POST /scim/Users` | Creates an account. A `userName` that is taken, in any case, gets `409` |
| `GET`, `PATCH`, `DELETE /scim/Users/<id>` | Reads, updates, or deletes one |
| `GET /scim/Groups` | Answers that there are none, because Entra's connection test may ask. Creating one is refused |
| `GET /scim/ServiceProviderConfig`, `/scim/Schemas` | Describe the endpoint, as SCIM asks |

- **What an account holds:** `userName`, `externalId`, `displayName`, `active`, the parts of a name, and email addresses. Creating an account leaves out anything else. Updating an attribute that accounts do not have is refused, so a mapping nobody planned shows up as an error.
- **Leaving and coming back:** Entra disables an account when its person leaves the scope, and deletes it only when the person is deleted for good. A disabled account can still be found, so a person who returns gets the same account, never a second one.
- **Both of Entra's forms:** today Entra writes `"op": "Replace"` and `"value": "False"`. It is moving to `"replace"` and `false`. The endpoint takes either.
- **An update is all or nothing.** If one part of it is refused, nothing is saved.
- **The app's log** shows each request's method, path, and result, but nothing after the path, which can name a person.

## 3. Where accounts are kept

✅ **Set up in all three tenants on December 15, 2026.** The app scales to zero and loses what it holds in memory, so accounts are kept in Azure Table Storage (`samples/service-desk/scim_store.py`). `entra-iac bootstrap <env> sample-app` sets it up, in the sample app's own resource group:

| What | Setting |
| --- | --- |
| Storage account `stidac<env><first 8 characters of the tenant ID>app` | Access keys off, no public access, HTTPS and TLS 1.2 only. It is separate from the account that holds the pipeline's state, because the app faces the public |
| Table `scim` | One record for each account, and one for each token the app has issued |
| The app's managed identity, `id-service-desk` | `Storage Table Data Contributor` on that table, and no other role in storage |
| The app's setting `IDAC_SCIM_TABLE` | The table's address |

- **One account for each `userName`.** The record's key is made from the name, and the table itself refuses a key that is taken, so two requests at once cannot both create the account.
- **If storage does not answer,** the endpoint answers `503` and Entra tries again later. It never says that an account is missing, which would make Entra create a second one.

**By hand,** as an administrator, in each tenant:

```powershell
$group = "rg-idac-<env>-sample"; $account = "stidac<env><first 8 characters of the tenant ID>app"
az storage account create --name $account --resource-group $group --location eastus --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 --https-only true --allow-blob-public-access false --allow-shared-key-access false --allow-cross-tenant-replication false
$table = "$(az storage account show --name $account --resource-group $group --query id -o tsv)/tableServices/default/tables/scim"
az resource create --id $table --api-version 2023-05-01 --properties '{}'
$identity = az identity show --name id-service-desk --resource-group $group --query principalId -o tsv
az role assignment create --role "Storage Table Data Contributor" --assignee-object-id $identity --assignee-principal-type ServicePrincipal --scope $table
az containerapp update --name service-desk --resource-group $group --set-env-vars "IDAC_SCIM_TABLE=https://$account.table.core.windows.net/scim"
```

**Check:** `az role assignment list --assignee $identity --all --query "[].{role:roleDefinitionName, scope:scope}"` lists that one role, on that one table. `<address>/scim` shows `"accounts"`.

## 4. How Entra signs in to it

⏳ **Built and tested, not connected to any tenant.** Entra uses the OAuth2 client credentials grant (`samples/service-desk/scim_token.py`):

1. Entra's provisioning service asks `POST /scim/token` for a token, with a client identifier and a secret.
2. The app compares them with its settings. It holds only the secret's hash, so nothing in its settings or its table gives anyone a credential that works.
3. The app answers with a random token of its own. It lasts an hour, and opens only the addresses in section 2. The table keeps its hash, so it survives a restart.

- **The secret opens nothing by itself.** It is sent only to get a token.
- **Cutting it off at once:** each token is tied to the connection it was issued for. A new secret, or removing either setting, refuses every token already issued.
- **The endpoint stays closed** until both settings are present: `IDAC_SCIM_CLIENT` and `IDAC_SCIM_SECRET_HASH`.

`entra-iac bootstrap <env> provisioning` connects a tenant (`src/entra_iac/provisioning.py`). An administrator runs it, after `sample-app`. It shows what is missing. Only `--apply` tests a connection, because the app then issues a token. With `--apply` it:

1. makes 256 random bits, and gives the app their hash;
2. waits until the app takes the new secret;
3. asks Entra to test the connection, and stops if the test fails, with nothing saved in Entra;
4. saves every setting in `service-desk-scim` at once, then reads them back and tests again.

| Setting in Entra | Value |
| --- | --- |
| `BaseAddress` | `<address>/scim` |
| `Oauth2TokenExchangeUri` | `<address>/scim/token` |
| `Oauth2ClientId` | `service-desk-scim` |
| `Oauth2ClientSecret` | The secret. Entra never shows it again |
| `SyncAll` | `false`: only assigned users |
| `SyncNotificationSettings` | Accidental-deletion protection on, with a limit of 2 |

The secret is never printed, written to a file, or passed to another program. If it might be known to someone, replace it with `--apply --new-secret`. Between steps 1 and 4 Entra still has the old secret, so a provisioning cycle that starts then fails and is tried again later. If a step fails, run the same command again.

Once a tenant is connected, `--apply` only tests the connection. If that test fails, nothing is changed, because Entra does not say whether the secret is wrong or something is down. Try again later, and replace the secret if it still fails.

**By hand,** as an administrator, in each tenant, with `$group` from section 3:

```powershell
$bytes = New-Object byte[] 32
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$secret = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
$sha = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($secret))
$hash = -join ($sha | ForEach-Object { $_.ToString("x2") })
az containerapp update --name service-desk --resource-group $group --set-env-vars "IDAC_SCIM_CLIENT=service-desk-scim" "IDAC_SCIM_SECRET_HASH=$hash" --output none
Set-Clipboard $secret
```

Then, in the admin center:

1. Go to **Enterprise apps > service-desk-scim > Provisioning**, and select **+ New configuration**.
2. For **Select authentication method**, choose **OAuth2 client credentials grant**. Enter the first three values in the table above, and paste the secret.
3. Select **Test connection**. If it passes, select **Create**. This also makes the provisioning job, which does nothing until it is started.
4. In **Properties**, turn on accidental-deletion prevention with a limit of 2, and keep the scope at assigned users and groups.
5. Clear the secret: `Set-Clipboard " "; Remove-Variable secret, bytes`.

**Check:** `<address>/scim` shows `"connected": true`, and `<address>/scim/Users` answers `401` in a browser.

## 5. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The plan did not say where provisioned accounts are kept | The sample app holds everything in memory, and scales to zero | Azure Table Storage, reached with the app's managed identity: see [section 3](#3-where-accounts-are-kept) |
| A new user name moves an account to a new record, and the app could stop half way | The record's key is made from the name, and the table cannot move a record in one step | The new record is written before the old one is removed. If both are ever found, the older is removed |
| Entra does not offer workload identity federation for a custom application, although Microsoft's guide says it does | The template for these applications supports two methods only: see [section 1](#1-what-phase-5-found-out-first) | OAuth2 client credentials, with a secret that only Entra holds. The check of Entra's signed token, built in pull request 46, was replaced before any tenant used it |
