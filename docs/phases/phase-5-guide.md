# Phase 5: what was built, and how to build it by hand

**Signed off on December 19, 2026.** Everything in Phase 5 is built and tested, and every item on its done-when list was met: see section 7. Codex reviewed it in two rounds, and all three of its findings were fixed: see section 6.

Phase 5 makes Entra create, update, disable, and delete accounts in the sample app, over SCIM 2.0. `service-desk-scim` is the application that does it, because Microsoft does not support provisioning for an ordinary app registration such as `service-desk`. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 4](phase-4-guide.md) guides, whose values are used here too.

Commands are for PowerShell. Replace anything in `<angle brackets>`. `<address>` is a tenant's sample app, from `checks/service-desk/addresses.json`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [What Phase 5 found out first](#1-what-phase-5-found-out-first) | ✅ Answered in Dev |
| 2 | [The endpoint](#2-the-endpoint) | ✅ Deployed in all three tenants; closed until a tenant is connected |
| 3 | [Where accounts are kept](#3-where-accounts-are-kept) | ✅ Set up in all three tenants |
| 4 | [How Entra signs in to it](#4-how-entra-signs-in-to-it) | ✅ Dev connected on December 17, 2026, and Test on December 19. Prod is not |
| 5 | [What the pipeline does](#5-what-the-pipeline-does) | ✅ Released on December 18, 2026: running in Dev, and in Test from December 19; off in Prod. A broken connection and its recovery, and the app's tokens, drilled in Dev on December 19 |
| 6 | [Problems found, and how they were fixed](#6-problems-found-and-how-they-were-fixed) | ✅ |
| 7 | [What Phase 5 proved](#7-what-phase-5-proved) | ✅ |

**Decisions made with the engineer:**
- **No new licenses** (December 15, 2026). Dev and Test stay on Entra ID Free. The phase is accepted only when provisioning works there end to end.
- **One secret per tenant, held only by Entra** (December 16, 2026). The first decision was no stored secret at all, through workload identity federation. Entra turned out not to offer that for a custom application: see [section 1](#1-what-phase-5-found-out-first).

## Phase diagrams

**Outcome:** Entra maintains accounts inside the sample app for users assigned to `service-desk-scim`. Provisioning runs in Dev and Test; Prod remains unconnected with no provisioning job. Each environment has its own endpoint, connection, and account storage.

### Configure the job, then let Entra run it

Show the administrator's connection setup, the release pipeline, and the running provisioning service as three separate parts. The pipeline configures the job; Entra performs the ongoing account updates.

```text
 ADMINISTRATOR SETUP
 [Connect sample app; save secret and connection settings in Entra]
                                  |
                                  v
 RELEASE PIPELINE: service-desk-scim.json + environment settings
 [Plan: read settings and changes]
                 |
                 v
 [Deploy: check same plan; create paused job; set user mappings]
                 |
                 v
         [Test connection] -- FAIL --> [Do not start; stop release]
                 |
                PASS
                 v
            [Start job] --> [Verify settings; job not in quarantine]
                 |
                 v
 ENTRA'S SCHEDULED PROVISIONING
 [Admin assigns users by hand] --> [Entra job: assigned users only]
                                               |
                                      SCIM account updates
                                               v
                                    [Sample app accounts]

 Scope: 8 user attributes; no groups; deletion protection checked.
 Dev: RUNNING       Test: RUNNING       Prod: OFF / no job
```

### Connect securely and keep accounts across restarts

The stored secret stays with Entra; the app holds its hash. Draw the token exchange separately from the account requests, with durable storage beside the app.

```text
  ENTRA SERVICE                SAMPLE APP                           TABLE STORAGE
        |                           |                                     |
        |-- ID + secret ----------->|                                     |
        |                           |-- Save token hash + expiry -------->|
        |<- Token (<= 1 hour) ------|                                     |
        |                           |                                     |
        |-- Token + SCIM request -->|                                     |
        |                           |<- Check saved token --------------->|
        |                           |<- Read/write account -------------->|
        |<- SCIM result ------------|                                     |
        |                           |                                     |

 Token request: /scim/token; account request: /scim/Users.
 App checks the client ID and secret against its configured hash.
 Its managed identity accesses this tenant's own SCIM table.
 Account records, disabled state, and valid tokens survive app restarts.
 No valid token -> request refused. The secret is not a bearer token.
 Storage is separate from the pipeline's Terraform state.
```

### One account follows the user's access

Use an account card that changes state rather than multiplying into new cards. Each change below reaches the sample app on a provisioning cycle; the administrator still controls assignments.

```text
 CHANGE IN ENTRA                          RESULT IN THE SAMPLE APP

 [Admin assigns access] ---- next cycle --> [Create ACTIVE account]
                                                    |
 [User details change] ----- next cycle --> [Update SAME account]
                                                    |
 [Admin removes access] ---- next cycle --> [SAME account DISABLED]
                                                    |
 [Admin restores access] --- next cycle --> [SAME account ACTIVE again]

 [User never assigned] ------------------> [No account created]

 Evidence: full lifecycle in Dev; initial account creation in Test.
           Unassigned test user absent in both. Prod provisioning OFF.
```

The lifecycle diagram shows removal of application access, which disables the account. The endpoint also supports deletion; it is not the normal result of removing an assignment.

## 1. What Phase 5 found out first

✅ **Checked on December 15 and 16, 2026,** as an administrator in Dev, with two temporary non-gallery applications that were then deleted. The first had nobody assigned, and an endpoint whose name could not resolve. The second was connected to Dev's sample app, with only test1 assigned and its job's schedule never started: see [the trial](#the-trial-in-dev).

| Question | Answer |
| --- | --- |
| Does Free allow a provisioning job for a custom application? | **Yes.** Entra created, configured, started, and paused one without a license refusal |
| Do users flow on Free? | **Yes.** On demand in the trial: test1 was created, disabled, and enabled again in the sample app. On schedule on December 18, 2026: the pipeline's job created test1's account in its next cycle. See [section 5](#5-what-the-pipeline-does) |
| Which template does a non-gallery application use? | `scim`, the default of the four offered |
| Does Entra refuse to start a job whose connection test failed? | **No.** It started one whose test had just failed, so the pipeline has to enforce that order |
| What does the template provision? | Users and groups. Groups have to be turned off |
| Can the saved settings be read back? | **Yes,** with the secret's value hidden, so verify can compare the rest |
| Can Entra connect with no stored secret? | **No.** Microsoft's guide says workload identity federation is supported for non-gallery applications, but the form in the admin center offers only **Bearer authentication** and **OAuth2 client credentials grant**. Graph agrees: the template's `SupportedAuthenticationTypes` lists those two |
| Does saving one setting keep the others? | **No.** Each save replaces them all. Saving only the scope removed the address, the client identifier, and the secret |

### The trial in Dev

**December 16, 2026,** through Graph, against Dev's real sample app:

| Step | What Entra did | What the sample app held |
| --- | --- | --- |
| test1 assigned, and provisioned on demand | Accepted the request. Its full answer was not kept, so the app's record is the evidence | One active account, with test1's sign-in name, nickname, and display name |
| Provisioned twice more, with nothing changed | `Skipped`, `RedundantExport` | The same account, unchanged |
| Assignment removed, and provisioned on demand | `Disable` | The same account, disabled, and still found by name |
| Assignment given back, and provisioned on demand | `Update` of `active` | The same account, active |
| The secret replaced, four times | Recovered by itself each time: twice at once, and twice within 25 seconds | The old secret refused at once |

- **New jobs start paused,** every 40 minutes once started, with groups turned on. Groups were turned off before anything was provisioned.
- **Deleting a job keeps the connection settings.**
- **Entra saves the token it gets,** and uses it again.
- **`auditLogs/provisioning` answers on Free,** but showed only one of the trial's events a few minutes later. The sample app's own record is what counts.
- **The default mapping sends 22 attributes.** The app keeps the ones [section 2](#2-the-endpoint) lists, and leaves the others out.

Afterwards the account, the job, and the temporary application were deleted, and the app's two connection settings were removed, which closed the endpoint again.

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

✅ **Dev was connected on December 17, 2026,** with the command below, on its first run. Test was connected the same way on December 19, 2026. Prod is not connected, and its endpoint stays closed. Entra uses the OAuth2 client credentials grant (`samples/service-desk/scim_token.py`):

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
4. saves every setting in `service-desk-scim` at once, reads them back, and tests again. Entra can go on using a replaced secret for some seconds, so this test is tried for up to two minutes.

| Setting in Entra | Value |
| --- | --- |
| `AuthenticationType` | `OAuth2ClientCredentialsGrant`. Without it, Entra's test sends no token at all |
| `BaseAddress` | `<address>/scim` |
| `Oauth2TokenExchangeUri` | `<address>/scim/token` |
| `Oauth2ClientId` | `service-desk-scim` |
| `Oauth2ClientSecret` | The secret. Entra never shows it again |
| `SyncAll` | `false`: only assigned users |
| `SyncNotificationSettings` | Accidental-deletion protection on, with a limit of 2 |

The secret is never printed, written to a file, or passed to another program. If it might be known to someone, replace it with `--apply --new-secret`. Between steps 1 and 4 Entra still has the old secret, so a provisioning cycle that starts then fails and is tried again later. If a step fails, run the same command again.

Once a tenant is connected, `--apply` only tests the connection. If that test fails, nothing is changed, because Entra does not say whether the secret is wrong or something is down. Try again later, and replace the secret if it still fails.

**By hand,** as an administrator, in each tenant, with `$group` from section 3.

First, check which image the app runs. This sign-in needs `29d085f`, the commit that last changed the app, or a later one that `sample-image.yml` has built. An app set up before December 16, 2026 runs `1bf4a21`, which cannot be connected. Move it if it is older:

```powershell
az containerapp show --name service-desk --resource-group $group --query "properties.template.containers[0].image" --output tsv
az containerapp update --name service-desk --resource-group $group --image ghcr.io/billmath2/service-desk-sample:29d085f00986e0fee03ab9782e140f78d226927e --output none
```

Then make the secret and give the app its hash:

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
2. For **Select authentication method**, choose **OAuth2 client credentials grant**. Enter the two addresses and the client identifier from the table above, and paste the secret.
3. Select **Test connection**. If it passes, select **Create**. This also makes the provisioning job, which does nothing until it is started.
4. In **Properties**, turn on accidental-deletion prevention with a limit of 2, and keep the scope at assigned users and groups.
5. Clear the secret: `Set-Clipboard " "; Remove-Variable secret, bytes`.

**Check:** `<address>/scim` shows `"connected": true`, and `<address>/scim/Users` answers `401` in a browser.

**Dev, December 17, 2026.** The preview showed the one missing piece, and `--apply` passed Entra's test with the new secret and again with the saved settings. Read back afterwards: the seven settings in the table, plus the token Entra keeps for itself (`Oauth2AccessToken`, shown only as `*`, and the time it was made). Nobody was assigned and there was no job, so no account was made. `/scim/Users` answered `401` with no token and with a made-up one.

**Test, December 19, 2026.** Test's app still ran an image from before this sign-in, so `entra-iac bootstrap test sample-app --apply` first moved it to the one Dev runs, `29d085f`. Nothing else in its setup changed. Then `--apply` here passed Entra's test with Test's own new secret, and again with the saved settings. The hashes held by Dev's app and Test's app were compared, printing only whether they matched. They differ, so neither tenant's secret opens the other's app. Prod's app still runs the earlier image, `1bf4a21`, and its endpoint stays closed.

## 5. What the pipeline does

✅ **Released on December 18, 2026** (pull request 49). Running in Dev, and in Test from December 19, 2026 (pull request 56); off in Prod. The pipeline makes the provisioning job, chooses what it sends, tests the connection, and only then starts it (`src/entra_iac/synchronization.py`). It never saves the connection settings, because Entra replaces all of them on each save: it checks them instead.

**What is sent.** `applications/service-desk-scim.json` lists the user attributes to send, each with its source as Entra's `scim` template writes it. The template maps 22. The pipeline keeps the 8 the app keeps, and removes the rest, because the app refuses an update to an attribute it does not know:

| Attribute in the app | From, in Entra |
| --- | --- |
| `userName` | `[userPrincipalName]`. Accounts are matched on it, so it must be kept |
| `active` | `Switch([IsSoftDeleted], , "False", "True", "True", "False")`. Entra disables an account with it when its user loses access, so it must be kept |
| `displayName` | `[displayName]` |
| `emails[type eq "work"].value` | `[mail]` |
| `name.givenName` | `[givenName]` |
| `name.familyName` | `[surname]` |
| `name.formatted` | `Join(" ", [givenName], [surname])` |
| `externalId` | `[mailNickname]` |

The file can only keep the template's own mappings: a source different from the template's is refused, and so is an attribute the template does not map. The refusal names only the attribute, because a source can hold a constant such as a name. Groups are never sent. Who is provisioned, and the limit on deletions, cannot be set in the file at all. The schema has no place for them, so a file cannot widen the scope or turn the protection off.

**Where.** Each environment turns provisioning on by naming its endpoint, `"provisioning": "<address>/scim"`. No two environments may name the same one, so a Dev run cannot reach Prod's accounts. Dev and Test are on. Prod is off until it is connected (section 4). Off, the pipeline makes no job, and pauses any that runs. That includes any active application made from the non-gallery template whose file has no provisioning at all, so a job made by hand is still found.

**The settings the pipeline checks but never saves:** a secret is saved; the method, `BaseAddress`, token address, and client identifier are those of the endpoint the file names; only users given access are provisioned; accounts are disabled when their users lose access (`SkipOutOfScopeDeletions` is not on); and deletion protection is on with a limit of 2. A refusal names the setting, never its value, and points to `entra-iac bootstrap <env> provisioning --apply`. That command notices each of these too, and puts them right with a new secret: its save replaces every setting, so `SkipOutOfScopeDeletions`, which it never saves, is turned off.

| Step | Identity | What it does |
| --- | --- | --- |
| Plan | `idac-read` | Reads the job, its mappings, the template's mappings, and the saved settings. Lists what to change, with the job each change acts on and everything a new mapping will send, so the approval covers exactly that. Stops if a setting is not what the setup script saves, if the file asks for a mapping the template does not have, or if there are two jobs |
| Deploy | `idac-deploy`, which owns `service-desk-scim` | Reads it all again, checks the settings at the moment of change, and stops if anything differs from the approved plan. Then, as needed: makes the job; sets the mappings; asks Entra to test the saved connection, up to six times ten seconds apart because the app may be starting; and only after a pass, starts the job. Reads it back |
| Verify | `idac-read` | Nothing is left to change, and the job is not in quarantine |

**Rehearsed in Dev on December 18, 2026,** as an administrator, with this module's own requests and nobody assigned. The first attempt made the job and set its mappings, then stopped at the connection test, with the job not started: see [section 6](#6-problems-found-and-how-they-were-fixed). After the fix, and with the app scaled to zero again, the job was made, mapped, tested, and started. Entra's test took 28.6 seconds, because it waited for the app to start. Read back, nothing was left to change: groups off, 8 user attributes, `userName` matched, the job scheduled `Active` every `PT40M`, not in quarantine. The job was then paused and deleted, so that the release makes it. The connection settings stayed, and still passed the pipeline's checks.

**The release, December 18, 2026.** Dev's plan listed three changes: make the job, send the 8 attributes and no groups, then test the connection and start the job. Deploy made them, and verify read back: `provisions only users given access, sending 8 attributes and no groups, matched on userName; its job runs (PT40M) and stops above 2 deletions`. Test and Prod verified `provisioning is off here; it has no job`. Nothing changed there, so the release asked for no Prod approval.

**The first scheduled cycle, December 18, 2026.** An administrator gave test1 the `User` role on `service-desk-scim` in Dev at 18:21 UTC; nobody else is assigned. The job's next cycle began at 18:29:32 UTC and succeeded in three seconds. Entra's own record of it: one user in scope, one exported. The app's status page, which shows counts and never who: one active account, where there had been none. The job stayed `Active`, with no error and no quarantine. No license beyond Free was needed.

**The lifecycle in Dev, December 18, 2026.** Each change reached the app on the job's next scheduled cycle. Cycles ran every 20 minutes that day, although the schedule says up to 40. Entra's counts come from the job's status. The app's counts come from its status page, which shows numbers and never who.

| Change in Entra (time UTC) | Cycle | Entra | The app |
| --- | --- | --- | --- |
| test1 given the `User` role (18:21) | 18:29 | 1 in scope, 1 exported | 1 active, 0 disabled: created |
| test1's role taken away (18:34) | 18:49 | 0 in scope, 1 exported | 0 active, 1 disabled: disabled, not deleted |
| test1's role given back (18:50) | 19:09 | 1 in scope, 1 exported | 1 active, 0 disabled: the same account enabled, with no second one |
| A fixed suffix added to test1's display name (19:24) | 19:29 | 1 in scope, 1 exported | The same account, now with the suffix |
| The suffix removed (19:31) | 19:49 | 1 in scope, 1 exported | The same account, as before |

test2 was never given access and never appeared: the app has only ever held one account. For the update, an administrator was given **Storage Table Data Reader** on the app's `scim` table alone, for the length of the test, and then had it removed. A script compared each attribute of the app's record with test1 in Entra and printed only whether it matched, never a value. Every attribute matched before the change. After the change, `displayName` carried the suffix on the same account, and after the undo it matched again. test1 has no given name, surname, or email in Entra, so Entra sent none, and the app kept none. Everything changed for the test was put back.

**A broken connection, and its recovery, in Dev, December 19, 2026.** Only the app's side was broken. Entra's saved settings stayed exactly as the setup script saves them, so the pipeline's checks of them passed, and only the live connection test could catch it. The release had to stop before starting the job, and the repair had to bring the job back with no second account.

| Step (time UTC) | By | Result |
| --- | --- | --- |
| The job paused (00:01) | Administrator, through Graph | `Paused`. Paused first, so that no scheduled cycle met the broken connection |
| The app given the hash of a random secret, thrown away at once (00:02) | Administrator, `az containerapp update` | The app refuses the secret Entra holds. It restarted as a new revision, still with 1 active account and 0 disabled |
| A release, started by hand (00:04) | The pipeline | Dev's plan: `test the connection, then start the job`. Deploy, after six tries ten seconds apart: `the connection test failed, so the job was not started: Microsoft Graph answered HTTP 400 CredentialValidationUnavailable`. Verify stopped, and Test and Prod did not run. The job stayed `Paused` |
| `entra-iac bootstrap dev provisioning --apply` (00:10) | Administrator | Changed nothing, and said why: `the settings are right, but the connection test failed ... replace the secret with --new-secret` |
| `entra-iac bootstrap dev provisioning --apply --new-secret` (00:10 to 00:11) | Administrator | A new secret on both sides, tested by Entra before it was saved, then read back and tested again. The app restarted again, still with 1 active and 0 disabled |
| A release, started by hand (00:12) | The pipeline | Deploy tested the connection and started the job. Verify: `its job runs (PT40M) and stops above 2 deletions`. Test and Prod had nothing to change |
| The job's cycles (00:13 and 00:33) | Entra | Both succeeded. The job `Active`, with no error and no quarantine. The app: 1 active, 0 disabled, the same single account |

The releases are runs `50415188355`, which failed as intended, and `50416228866`, in the repository's public Actions list. Neither cycle had anything to send: a cycle counts only users who changed since the one before. The new secret was proven by Entra's connection test, which gets a token from the app and then uses it to look for an account, and which passed three times. Accounts survived both restarts. No account was disabled then, so whether a disabled one survives a restart is still to be shown.

**By hand,** as an administrator, in Dev only:

1. Pause the job: **Enterprise apps > service-desk-scim > Provisioning > Stop provisioning**.
2. Break the app's side. With `$group` from section 3, run the first five lines of section 4's block, which make a secret and its hash. Then:

   ```powershell
   az containerapp update --name service-desk --resource-group $group --set-env-vars "IDAC_SCIM_SECRET_HASH=$hash" --output none
   Remove-Variable secret, bytes
   ```

3. Start a release: **Actions > Release > Run workflow**, on `main`. Dev's deploy fails at the connection test, and the job stays paused.
4. Run `entra-iac bootstrap dev provisioning --apply`. When it says the test failed, run it again with `--apply --new-secret`.
5. Start a release again. Dev's deploy starts the job.

**Check:** section 5's check shows the job `Active`, and `<address>/scim` shows the same counts as before.

**Tokens, in Dev, December 19, 2026.** These checks need a token held by someone other than Entra, which keeps its own. So for the drill, the app was connected to two secrets that existed only in the drill script's memory, and were never printed or written down. The job was paused first. Afterwards the setup script made a new secret that only Entra holds. Every request about accounts named only a test account the drill made, `token-drill@example.invalid`, which matches nobody in Entra. Times are UTC.

| Step | Result |
| --- | --- |
| The app given drill secret A's hash (02:55) | A got a token once the app had restarted |
| A token asked for with a wrong client identifier, with a wrong secret, and with the hash the app holds given as the secret. Secret A sent as a bearer token | All four refused with `401` |
| Token T1, from secret A | Opened the endpoint. With it, a test account was made, disabled: the app showed 1 active, 1 disabled |
| The app restarted with its settings unchanged, with `az containerapp revision restart` (02:56) | A new replica, and none of the old ones. T1 still opened the endpoint, and found the test account, still disabled. Still 1 active, 1 disabled |
| The test account deleted with T1 | `204`. 1 active, 0 disabled |
| The app given drill secret B's hash (02:57) | Once B got a token, T1 was refused with `401`, three times in a row. Token T2, from B, opened the endpoint |
| The app's connection turned off, by removing its client identifier and hash (02:58) | T2 refused with `404`, three times. `/scim` showed `"connected": false`, with the accounts still counted |
| `entra-iac bootstrap dev provisioning --apply` (02:59 to 03:00) | Found `the app has no secret to expect`, and made a new secret that only Entra holds: tested, saved, read back, and tested again |
| A release, started by hand: run `50434989637` (03:01) | Dev tested the connection and started the job. Test and Prod had nothing to change. The job's cycles at 03:01 and 03:21 succeeded, with no error and no quarantine: 1 active, 0 disabled |

"Refused at once" means from the first request that the app's new settings answer. While a new revision starts, the old one goes on answering with the old settings: here, for up to 40 seconds.

A token is tied to the exact client identifier and hash it was issued under. If the very same settings were put back by hand, a token that had not expired would work again. The setup script always makes a new secret, so this does not happen in normal use.

A first run, at 02:15, stopped at the restart. The drill's own script did not allow for Azure answering with an error while the app restarted. Its cleanup deleted the test account. After the fix, the run above started again from the beginning.

**By hand,** as an administrator, in Dev only, with the job paused as in the drill above:

1. With `$group` from section 3, run the first five lines of section 4's block, then give the app the hash:

   ```powershell
   az containerapp update --name service-desk --resource-group $group --set-env-vars "IDAC_SCIM_SECRET_HASH=$hash" --output none
   ```

2. Get a token, and use it. A refusal shows as an error with its status, such as `(401) Unauthorized`.

   ```powershell
   $form = @{ grant_type = "client_credentials"; client_id = "service-desk-scim"; client_secret = $secret }
   $token = (Invoke-RestMethod -Method Post -Uri "<address>/scim/token" -Body $form).access_token
   $headers = @{ Authorization = "Bearer $token" }
   $filter = [uri]::EscapeDataString('userName eq "token-drill@example.invalid"')
   Invoke-RestMethod -Uri "<address>/scim/Users?filter=$filter" -Headers $headers
   ```

3. Make the test account, disabled:

   ```powershell
   $body = '{"schemas":["urn:ietf:params:scim:schemas:core:2.0:User"],"userName":"token-drill@example.invalid","active":false}'
   $made = Invoke-RestMethod -Method Post -Uri "<address>/scim/Users" -Headers $headers -ContentType "application/scim+json" -Body $body
   ```

4. Restart the app, then run step 2's last line again. It still finds the account, disabled.

   ```powershell
   $revision = az containerapp show --name service-desk --resource-group $group --query properties.latestReadyRevisionName --output tsv
   az containerapp revision restart --name service-desk --resource-group $group --revision $revision
   ```

5. Delete the test account: `Invoke-RestMethod -Method Delete -Uri "<address>/scim/Users/$($made.id)" -Headers $headers`.
6. Keep the token with `$old = $headers`. Run step 1 again, for a new secret, and repeat step 2's first three lines until the new secret gets a token. Then `Invoke-RestMethod -Uri "<address>/scim/Users?filter=$filter" -Headers $old` is refused with `401`.
7. Turn the connection off: `az containerapp update --name service-desk --resource-group $group --remove-env-vars IDAC_SCIM_CLIENT IDAC_SCIM_SECRET_HASH --output none`. Once `<address>/scim` shows `"connected": false`, every token is refused with `404`.
8. Clear the secrets and tokens: `Remove-Variable secret, bytes, form, token, headers, old`. Then run `entra-iac bootstrap dev provisioning --apply`, and start a release to start the job.

**Test, December 19, 2026.** Pull request 56 named Test's endpoint. In its release, run `50494229638`, Test's plan listed the same three changes as Dev's first. Deploy made them, with no approval needed in Test, and verify read back the same line as Dev's. Dev had nothing to change, and Prod verified `provisioning is off here; it has no job`. An administrator then gave test1 the `User` role in Test at 13:46 UTC; nobody else is assigned. The job's next cycle began at 14:03:24 UTC and succeeded in two seconds, with one user in scope and one exported. Test's app, which had held no accounts, then showed 1 active and 0 disabled. The job stayed `Active`, with no error and no quarantine. test2 was never given access.

**Permission.** `idac-read` gains `Synchronization.Read.All` in each tenant, through `entra-iac bootstrap <env> identities`; granted in all three tenants on December 18, 2026. Microsoft documents it for reading jobs, schemas, and templates. Microsoft documents no permission for reading the saved settings, only for saving them. Dev's first plan, signed in as `idac-read`, read and checked them, so `Synchronization.Read.All` is enough. If Graph ever refuses, the plan stops before anything changes, and says `HTTP 403`. `idac-deploy` needs nothing new: Microsoft documents `Application.ReadWrite.OwnedBy` for every request it makes here.

**By hand,** as an administrator, in each tenant: go to **App registrations > idac-read > API permissions > Add a permission > Microsoft Graph > Application permissions**, tick `Synchronization.Read.All`, and select **Add permissions**. Then select **Grant admin consent**. Leave its other permissions as they are. **Check:** Phase 3's check of `idac-read` ([Phase 3 guide](phase-3-guide.md)) now shows three permissions, and nothing else: `9a5d68dd-52b0-4cc2-bd40-abcf44ac3a30`, `7ab1d382-f21e-4acd-a863-ba3e13f7da61`, and `5ba43d2f-fa88-4db2-bd1c-a67c5f0fb1ce`, which is `Synchronization.Read.All`.

**By hand,** as an administrator, in each tenant that is on:

1. Go to **Enterprise apps > service-desk-scim > Provisioning**. If there is no job yet, the **+ New configuration** in section 4 makes one.
2. In **Attribute mapping**, open **Provision Microsoft Entra ID Groups**, set **Enabled** to **No**, and save.
3. Open **Provision Microsoft Entra ID Users**. Delete every mapping that is not in the table above, and save. Leave the 8 as they are, including **Matching precedence** 1 on `userName`.
4. In **Properties**, check that the scope is assigned users and groups, and that accidental-deletion prevention is on with a limit of 2. If not, run section 4 again with `--new-secret` rather than changing them here.
5. Select **Test connection**. Only if it passes, select **Start provisioning**.

**Check,** read only, in PowerShell:

```powershell
$sp = az ad sp list --display-name service-desk-scim --query "[0].id" --output tsv
$base = "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/synchronization"
az rest --url "$base/jobs" --query "value[].{job:id, schedule:schedule.state, every:schedule.interval, status:status.code}" --output table
$job = az rest --url "$base/jobs" --query "value[0].id" --output tsv
az rest --url "$base/jobs/$job/schema" --query "synchronizationRules[0].objectMappings[].{object:sourceObjectName, on:enabled, sent:length(attributeMappings)}" --output table
```

One job, scheduled `Active`, every `PT40M`; `Group` off; `User` on with 8 attributes.

## 6. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The plan did not say where provisioned accounts are kept | The sample app holds everything in memory, and scales to zero | Azure Table Storage, reached with the app's managed identity: see [section 3](#3-where-accounts-are-kept) |
| A new user name moves an account to a new record, and the app could stop half way | The record's key is made from the name, and the table cannot move a record in one step | The new record is written before the old one is removed. If both are ever found, the older is removed |
| Entra does not offer workload identity federation for a custom application, although Microsoft's guide says it does | The template for these applications supports two methods only: see [section 1](#1-what-phase-5-found-out-first) | OAuth2 client credentials, with a secret that only Entra holds. The check of Entra's signed token, built in pull request 46, was replaced before any tenant used it |
| Entra's connection test failed in Dev with `401`, although the secret was right | The settings did not name the method, so Entra called the endpoint with no token | `AuthenticationType` is saved with the other settings, and compared with them |
| Entra's test failed just after a secret was replaced | Entra went on using the old secret for some seconds. It worked again within 25 | The script tries that test again for up to two minutes |
| The rehearsal in Dev stopped at the connection test, with the job made and mapped but not started | The app had scaled to zero. Entra's test waited for it to start, longer than the pipeline's 30 seconds | A test that does not answer in time is tried again, like one that fails. It changes nothing, so trying again is safe |
| A test of a token's expiry could fail by chance (found by Codex) | It read the real clock after the token was issued, and the app cuts the expiry to a whole second | The test fixes the clock first, then checks one second before the recorded expiry and at it |
| The by-hand steps did not move an older app to the image with this sign-in, or give `idac-read` its new permission (found by Codex) | Only the setup scripts did both | Sections 4 and 5 now include them, with checks |
| The runbook said never to save the settings in the admin center, which the guide's by-hand steps do (found by Codex) | The rule was written for Graph, where a partial save loses the rest | The rule is now never to save part of the settings through Graph |

## 7. What Phase 5 proved

| Done when | Evidence |
| --- | --- |
| Creating, updating, removing, and re-adding a user each reach the target system without creating duplicates, and out-of-scope users never appear | Section 5, the lifecycle in Dev on December 18, 2026: test1's account was created, disabled, enabled again, and updated, and it was always the same account. In Test on December 19, the first cycle created test1's account. test2 was never given access, and appeared in neither app |
| A broken connection stops the job before it starts | Section 5, December 19: with only the app's side broken, Dev's release stopped at the connection test, and the job stayed paused. The plan also asked for a spike in deletions to trip the protection. That was dropped, because only one user is given access here: see [Tests to consider for later releases](../future-tests.md). The limit stays set, and every plan checks it |
| The app gives no token for a wrong client identifier, a wrong secret, or the hash it holds. One tenant's secret does not work in another | Section 5, the token drill: all three were refused with `401`. Section 4: the hashes held by Dev's app and Test's app differ |
| The SCIM endpoint accepts one kind of credential only: an unexpired token the app issued in that tenant. The secret itself opens nothing | The token drill: the secret sent as a bearer token was refused. Section 4: no token, and a made-up one, were refused. A token is tied to its tenant's connection. That it expires after an hour is proven by the app's tests (`tests/unit/test_sample_scim.py`), not by waiting an hour in a tenant |
| Accounts, their disabled state, and a valid token survive a restart of the app | The token drill: after `az containerapp revision restart`, the token still worked, and the test account was still there, still disabled. In the broken-connection drill, the accounts survived two more restarts |
| Results are checked in the target system. A successful Graph call is not enough | Every result above was read from the app: its counts and, for the update, its record compared with Entra |
| A replaced secret and a paused job are both recovered. Replacing the secret, or turning the connection off in the app, refuses at once every token already issued | The broken-connection drill: `--new-secret` and a release brought the paused job back. The token drill: an issued token was refused from the first request the new settings answered, after a new secret and after the connection was turned off |

**Evidence the plan asks for:** the attribute mapping, the lifecycle results, and the target account state are in section 5. The operations runbook is [provisioning.md](../runbooks/provisioning.md). It also shows how to turn provisioning off in a tenant.
