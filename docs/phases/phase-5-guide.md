# Phase 5: what was built, and how to build it by hand

**In progress.** This guide records each part as it is built and released.

Phase 5 makes Entra create, update, disable, and delete accounts in the sample app, over SCIM 2.0. `service-desk-scim` is the application that does it, because Microsoft does not support provisioning for an ordinary app registration such as `service-desk`. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 4](phase-4-guide.md) guides, whose values are used here too.

Commands are for PowerShell. Replace anything in `<angle brackets>`. `<address>` is a tenant's sample app, from `checks/service-desk/addresses.json`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 5 found out first](#1-what-phase-5-found-out-first) | ✅ Answered for setup; users flowing is proven later |
| 2 | [The endpoint](#2-the-endpoint) | ⏳ Built and tested; not deployed |
| 3 | [Where accounts are kept](#3-where-accounts-are-kept) | ⏳ Built and tested; not set up in any tenant |
| 4 | [How Entra signs in to it](#4-how-entra-signs-in-to-it) | ⏳ Built and tested; not connected |
| 5 | [Problems found, and how they were fixed](#5-problems-found-and-how-they-were-fixed) | Ongoing |

**Decisions made with the engineer at the start, December 15, 2026:**
- **No stored secret.** Entra proves itself through workload identity federation. The plan's first choice, one long-lived token per tenant, is the fallback.
- **No new licenses.** Dev and Test stay on Entra ID Free. The phase is accepted only when provisioning works there end to end.

Codex reviewed and signed off this change to the plan before anything was built.

## 1. What Phase 5 found out first

✅ **Checked on December 15, 2026,** as an administrator in Dev, with a temporary non-gallery application and provisioning job that were then deleted. Nobody was assigned, and the endpoint's name could not resolve, so no user data went anywhere.

| Question | Answer |
| --- | --- |
| Does Free allow a provisioning job for a custom application? | **Yes.** Entra created, configured, started, and paused one without a license refusal. Whether users flow is proven once the endpoint is connected |
| Which template does a non-gallery application use? | `scim`, the default of the four offered |
| Does Entra refuse to start a job whose connection test failed? | **No.** It started one whose test had just failed, so the pipeline has to enforce that order |
| What does the template provision? | Users and groups. Groups have to be turned off |
| Can the saved settings be read back? | **Yes,** with the token's value hidden, so verify can compare them |

## 2. The endpoint

⏳ **Built and tested, not deployed.** It is in `samples/service-desk/scim.py`:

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

⏳ **Built and tested, not set up in any tenant.** The app scales to zero and loses what it holds in memory, so accounts are kept in Azure Table Storage (`samples/service-desk/scim_store.py`). `entra-iac bootstrap <env> sample-app` sets it up, in the sample app's own resource group:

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

⏳ **Built and tested, not connected to any tenant.** No secret is stored on either side (`samples/service-desk/scim_token.py`):

1. Entra's provisioning service asks `POST /scim/token` for a token. It presents a short-lived token that Entra signed, naming this tenant's workload identity.
2. The app checks:
   - the request is the `client_credentials` grant, for the client identifier in its settings;
   - Entra's signature, with RS256 only, using this tenant's keys from Microsoft's address for them;
   - the issuer is this tenant, and the audience and the calling application are exactly the ones in its settings. A list of audiences is refused;
   - the token is valid now, give or take two minutes.
3. The app answers with a random token of its own. It lasts an hour, and opens only the addresses in section 2. The table keeps its hash, so it survives a restart, and reading the table gives nobody a token that works.

- **Cutting it off at once:** each token is tied to the connection it was issued for. Changing or removing any of the settings refuses every token already issued.
- **A refusal says why.** For a token Entra really signed, it names the audience or the calling application it found. Microsoft's pages give the audience in three forms, so this shows which one Entra sends.
- **Keys:** Microsoft can change its signing keys at any time, so an unknown key makes the app fetch them again, at most once a minute.

The endpoint stays closed until all three settings are present: `IDAC_SCIM_CLIENT`, `IDAC_SCIM_AUDIENCE`, and `IDAC_SCIM_CALLER`. They are set when a tenant is connected.

## 5. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The plan did not say where provisioned accounts are kept | The sample app holds everything in memory, and scales to zero | Azure Table Storage, reached with the app's managed identity: see [section 3](#3-where-accounts-are-kept) |
| A new user name moves an account to a new record, and the app could stop half way | The record's key is made from the name, and the table cannot move a record in one step | The new record is written before the old one is removed. If both are ever found, the older is removed |
