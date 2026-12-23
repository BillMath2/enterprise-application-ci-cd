# Phase 0: what was built, and how to build it by hand

**Signed off on December 11, 2026.** Everything in Phase 0 is built and tested in all three tenants. Codex reviewed it in two rounds, and every finding was fixed.

Use this guide to review everything that was done, or to rebuild it without the scripts. Each section says what exists, why, how to make it by hand, and how to check it. For the overall picture and every permission, see [Architecture](../architecture.md).

## Contents

| # | Section | Status |
| --- | --- | --- |
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [Tenants, domains, and subscriptions](#1-tenants-domains-and-subscriptions) | ✅ |
| 2 | [Administrator and emergency accounts](#2-administrator-and-emergency-accounts) | ✅ |
| 3 | [Domain and GitHub account security](#3-domain-and-github-account-security) | ✅ |
| 4 | [What already existed in Prod](#4-what-already-existed-in-prod) | ✅ |
| 5 | [The repository and its checks](#5-the-repository-and-its-checks) | ✅ |
| 6 | [GitHub repository settings](#6-github-repository-settings) | ✅ |
| 7 | [Private storage](#7-private-storage) | ✅ |
| 8 | [Pipeline identities](#8-pipeline-identities) | ✅ |
| 9 | [GitHub environments](#9-github-environments) | ✅ |
| 10 | [The sign-in test](#10-the-sign-in-test) | ✅ |
| 11 | [The release pipeline](#11-the-release-pipeline) | ✅ |
| 12 | [Drills](#12-drills) | ✅ Dev |
| 13 | [Test and Prod](#13-test-and-prod) | ✅ |
| 14 | [Problems found, and how they were fixed](#14-problems-found-and-how-they-were-fixed) | Ongoing |
| 15 | [How to remove it all](#15-how-to-remove-it-all) | Reference |

## Phase diagrams

Phase 0 delivers one minimal application to three separate environments through a checked, repeatable release.

**Release path and isolation.** Show three separate tenant boxes joined by promotion gates; only the code moves between them.

![Overview](media/phase-0-1.png)

Pull request checks have no tenant credentials. Prod approval is a deliberate pause by the same engineer in solo mode, with no administrator bypass.

**Identity and trust boundaries.** Draw two job lanes inside each environment, with the administrator setting up their trust once.

![Overview2](media/phase-0-2.png)

The pipeline cannot change its own identities. The administrator maintains those identities, and the private storage keeps full plans and deployment records.

## Values used below

These are identifiers, not secrets.

| Name | Dev | Test | Prod |
| --- | --- | --- | --- |
| Domain | `dev.barndogcorp.com` | `test.barndogcorp.com` | `barndogcorp.com` |
| Tenant ID | `bae113fe-c5a7-4575-8bc6-83b53fc19e4d` | `221d9498-364a-45f5-9eca-8bb5c5f517c1` | `93981eba-ea10-4b66-a2c6-1fb824b6645f` |
| Resource group | `rg-idac-dev` | `rg-idac-test` | `rg-idac-prod` |
| Storage account | `stidacdevbae113fe` | `stidactest221d9498` | `stidacprod93981eba` |

The storage account name is `stidac`, then the environment, then the first eight characters of the tenant ID. Storage names are shared by all of Azure, so this keeps them unique.

Commands are for PowerShell. Replace anything in `<angle brackets>`. Subscription IDs and account names are left out, because this repository is public.

## 1. Tenants, domains, and subscriptions

**What exists:** three separate Entra workforce tenants. Each has its own verified domain and its own Azure subscription.

**Why:** some settings apply to a whole tenant, so each environment needs its own. See [decision 1](../decisions/0001-three-tenants.md) and [decision 3](../decisions/0003-one-subscription-per-tenant.md).

**By hand, for each tenant**

1. Create a **workforce** tenant. Do not choose **External**, because external tenants lack features that later phases need.
2. In the [Entra admin center](https://entra.microsoft.com), open **Domain names** > **Custom domain names** > **Add custom domain**, and enter the domain.
3. Copy the TXT record it shows. At the DNS host, add that record for the domain or subdomain.
4. Select **Verify**, then **Make primary**.
5. In the [Azure portal](https://portal.azure.com), switch to the tenant and open **Subscriptions** > **Add**. On the **Advanced** tab, set **Subscription directory** to this tenant.

**Check**

- Each domain must return its own tenant ID. This needs no sign-in:

  ```powershell
  'dev.barndogcorp.com','test.barndogcorp.com','barndogcorp.com' | ForEach-Object {
    "$_ -> " + (Invoke-RestMethod "https://login.microsoftonline.com/$_/v2.0/.well-known/openid-configuration").issuer
  }
  ```

- In the Azure portal, each tenant must list one subscription marked **Active**. A subscription chosen while creating a tenant only pays for it and does not count.

## 2. Administrator and emergency accounts

**What exists:** one everyday administrator in each tenant, two emergency accounts in Prod, and one each in Dev and Test. All of them use passkeys. Security defaults are on in all three tenants, so MFA is compulsory.

**Why:** if a sign-in rule or a DNS problem locks out the everyday account, an emergency account still works. That is why emergency accounts use the `.onmicrosoft.com` domain.

**By hand, for each tenant**

1. In the Entra admin center, open **Users** > **New user** > **Create new user**.
2. Create the everyday administrator on the custom domain. On **Assignments**, add the **Global Administrator** role.
3. Create the emergency account. Open the menu after the **@** and choose the name ending in `.onmicrosoft.com`. Give it the same role.
4. Give the everyday administrator access to Azure, because the Entra role does not include it. Open **Subscriptions** > the subscription > **Access control (IAM)** > **Add role assignment** > **Owner**.
5. Sign in as each account in a private browser window at [mysignins.microsoft.com/security-info](https://mysignins.microsoft.com/security-info). Choose **Add sign-in method** > **Passkey**. Save emergency passkeys to a security key or phone, not only to one computer.
6. Open **Overview** > the **Properties** tab, scroll to the bottom, and make sure it says the organization is protected by security defaults.

**Check:** open a new private window, go to the Azure portal, and sign in as each emergency account. It passes if you get in with the passkey and never type a password.

## 3. Domain and GitHub account security

**What exists:** the domain account and the GitHub account both require two-factor authentication. The domain has auto-renewal and a transfer lock.

**Why:** whoever controls DNS can redirect addresses under the domain, and the GitHub account controls deployments to every tenant.

**By hand**

1. At Namecheap, turn on two-factor authentication for the account. It covers DNS too, because Namecheap also hosts the DNS.
2. Open **Domain List** > **Manage** for the domain, and turn on **Auto-Renew**.
3. On the **Sharing & Transfer** tab, set **Domain Lock** to **Lock**.
4. On GitHub, open **Settings** > **Password and authentication** and turn on two-factor authentication. Save the recovery codes offline.

**Check:** `Resolve-DnsName barndogcorp.com -Type NS` lists `registrar-servers.com` names, which belong to Namecheap.

## 4. What already existed in Prod

**What exists:** [protected-objects.json](../../policies/protected-objects.json) lists ten objects that were in Prod first: three applications, five service principals, and two groups. The pipeline refuses to change them.

**Why:** Prod already held a lab, including users synced from an on-premises Active Directory. Users are blocked as a type, so their IDs are not published.

**By hand**

1. In the Entra admin center for Prod, open **App registrations** > **All applications**. Open each one and copy its **Object ID**.
2. Open **Enterprise applications**, clear the application type filter, and find the entries that Microsoft does not own. Include managed identities. Copy each **Object ID**.
3. Open **Groups** and copy each **Object ID**.
4. Add them to the `prod` list in the file, with the type of each.

**Check:** run `entra-iac validate`. Access packages could not be read at this point, so check for those before Phase 7.

## 5. The repository and its checks

**What exists**

| Path | Purpose |
| --- | --- |
| `environments/` | One file per tenant |
| `applications/` | One file per application. `service-desk` is the first |
| `policies/` | Allowed permissions, approved removals, and protected objects |
| `schemas/` | The shape each file must have |
| `src/entra_iac/` | The checks, the setup tool, the sign-in test, and the pipeline |
| `bootstrap/terraform/` | The pipeline identities |
| `terraform/` | The applications that get deployed |
| `tests/` | Tests, including one that breaks each rule on purpose |
| `.github/workflows/` | `ci.yml`, `signin-test.yml`, `release.yml`, and `deploy-environment.yml` |

**Why:** every change is a file, so it can be reviewed, tested, and traced.

**By hand:** install Python 3.11 or later, Terraform 1.17, the Azure CLI, and the GitHub CLI:

```powershell
winget install --id Python.Python.3.11 --exact
winget install --id Hashicorp.Terraform --exact
winget install --id Microsoft.AzureCLI --exact
winget install --id GitHub.cli --exact
```

Open a new terminal, then run this in the repository folder:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps -e .
```

**Check**

```powershell
entra-iac validate        # every file follows the rules
entra-iac check-tenants   # every domain matches its tenant ID
pytest                    # every rule catches its mistake
```

## 6. GitHub repository settings

**What exists, and why**

| Setting | Value | Why |
| --- | --- | --- |
| Rule on `main` | Pull request required, `ci` check must pass, no force push, no deletion, no exceptions | Nothing reaches a tenant without passing the checks |
| Approvals on `main` | None required | GitHub does not let you approve your own pull request |
| Outside contributors | Every workflow run needs approval | Strangers cannot run code here |
| Allowed actions | GitHub's own, plus `hashicorp/setup-terraform`, pinned to an exact commit | Limits what a compromised action could do |
| Default token | Read-only | Each job asks for more only when it needs it |
| Secret scanning and push protection | On | Blocks recognizable secrets |
| Dependabot security updates | On | Proposes fixes for known weaknesses |

**By hand,** in the repository's **Settings**

1. **Rules** > **Rulesets** > **New branch ruleset**. Name it `Protect main`, set it to **Active**, target the default branch, and leave the bypass list empty. Turn on **Restrict deletions**, **Block force pushes**, and **Require a pull request before merging** with 0 approvals. Turn on **Require status checks to pass** and **Require branches to be up to date**, and add the check `ci`.
2. **Actions** > **General**. Choose to allow only selected actions, allow those created by GitHub, and add `hashicorp/setup-terraform@*`. Require actions to be pinned to a full commit SHA. Require approval for all external contributors. Set workflow permissions to read-only.
3. **Advanced Security**. Turn on Dependabot alerts, Dependabot security updates, secret scanning, and push protection.

**Check:** open a pull request. The **Merge** button must stay blocked until `ci` passes.

## 7. Private storage

**What exists in Dev:** one storage account with three containers.

| Container | Holds | Who can change it |
| --- | --- | --- |
| `state-bootstrap` | Terraform's record of the pipeline identities | The administrator |
| `state-deploy` | Terraform's record of deployed applications | `idac-deploy`, and the administrator for repairs |
| `evidence` | Plans, deployment records, and error details | Pipeline identities can add records, but cannot change or delete them for 90 days. The policy is left unlocked, so an administrator can remove it to tear everything down |

**Why:** these records cannot go in a public repository.

**The quick way:** `entra-iac bootstrap dev storage`, then again with `--apply`.

**By hand**

1. Sign in and choose the subscription:

   ```powershell
   az login --tenant bae113fe-c5a7-4575-8bc6-83b53fc19e4d
   $sub  = az account show --query id -o tsv
   $rg   = 'rg-idac-dev'
   $acct = 'stidacdevbae113fe'
   ```

2. Turn on the storage service, then create the group and the account:

   ```powershell
   az provider register --namespace Microsoft.Storage --wait
   az group create --name $rg --location eastus
   az storage account create --name $acct --resource-group $rg --location eastus --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 --https-only true --allow-blob-public-access false --allow-shared-key-access false --allow-cross-tenant-replication false
   ```

3. Keep old versions, and keep deleted items for 30 days:

   ```powershell
   az storage account blob-service-properties update --account-name $acct --resource-group $rg --enable-versioning true --enable-delete-retention true --delete-retention-days 30 --enable-container-delete-retention true --container-delete-retention-days 30
   ```

4. Create the containers, and keep the evidence unchangeable for 90 days. Do not lock the policy: a locked policy can never be removed, even at teardown.

   ```powershell
   'state-bootstrap','state-deploy','evidence' | ForEach-Object {
     az storage container-rm create --name $_ --storage-account $acct --resource-group $rg --public-access off
   }
   az storage container immutability-policy create --account-name $acct --container-name evidence --resource-group $rg --period 90
   ```

5. Give yourself access. Being an Owner does not let you read the files:

   ```powershell
   $me   = az ad signed-in-user show --query id -o tsv
   $base = "/subscriptions/$sub/resourceGroups/$rg/providers/Microsoft.Storage/storageAccounts/$acct/blobServices/default/containers"
   az role assignment create --assignee-object-id $me --assignee-principal-type User --role "Storage Blob Data Contributor" --scope "$base/state-bootstrap"
   az role assignment create --assignee-object-id $me --assignee-principal-type User --role "Storage Blob Data Reader" --scope "$base/evidence"
   ```

6. Give yourself write access to `state-deploy`, then create the first, empty state file. `idac-read` is not allowed to create it.

   ```powershell
   az role assignment create --assignee-object-id $me --assignee-principal-type User --role "Storage Blob Data Contributor" --scope "$base/state-deploy"
   Push-Location <repository folder>\terraform\stacks\deploy
   $env:ARM_USE_CLI = 'true'
   terraform init -reconfigure "-backend-config=storage_account_name=$acct" "-backend-config=tenant_id=bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
   Pop-Location
   ```

   `-reconfigure` points Terraform at this tenant's storage even if it last worked with another tenant. Never let Terraform copy (migrate) state from one tenant to another.

   A new role can take a few minutes to work. If it says the request is not authorized, wait and try again.

**Check:** in the Azure portal, open the storage account. Under **Configuration**, anonymous access and storage account key access must both be disabled. Open the `evidence` container and look at **Access policy**. It must show a 90-day time-based retention policy.

## 8. Pipeline identities

**What exists in Dev:** two app registrations, with no password, no certificate, and no owner.

| Identity | Graph permission | Storage roles | Trusts this GitHub environment |
| --- | --- | --- | --- |
| `idac-read` | `Application.Read.All` | Reader on `state-deploy`; Contributor on `evidence` | `dev-read` |
| `idac-deploy` | `Application.ReadWrite.OwnedBy` | Contributor on `state-deploy` and `evidence` | `dev` |

**Why:** planning and checking should never use an identity that can change things. See [decision 4](../decisions/0004-split-identities-by-damage.md).

**The quick way:** `entra-iac bootstrap dev identities`, then again with `--apply`.

**By hand, once for each identity**

1. In the Entra admin center, open **App registrations** > **New registration**. Enter the name, choose **this organizational directory only**, leave the redirect empty, and register it.
2. Open **Owners** and remove yourself. The portal makes you an owner, and an owner could add a password and act as the pipeline. Do the same for its entry under **Enterprise applications**.
3. Open **API permissions**. Remove `User.Read` if it is there. Choose **Add a permission** > **Microsoft Graph** > **Application permissions**, and tick the one permission in the table. Then select **Grant admin consent**.
4. Open **Certificates & secrets** > **Federated credentials** > **Add credential** > **Other issuer**, and enter:

   | Field | Value |
   | --- | --- |
   | Issuer | `https://token.actions.githubusercontent.com` |
   | Subject for `idac-read` | `repo:BillMath2@214894313/enterprise-application-ci-cd@1491718364:environment:dev-read` |
   | Subject for `idac-deploy` | `repo:BillMath2@214894313/enterprise-application-ci-cd@1491718364:environment:dev` |
   | Name | `github-dev-read` or `github-dev` |
   | Audience | `api://AzureADTokenExchange` |

   The numbers are GitHub's permanent IDs for the owner and the repository. They stop a copy with the same name from being trusted. A rebuilt repository has a new number, which this command shows:

   ```powershell
   gh api repos/<owner>/<repository>/actions/oidc/customization/sub
   ```

5. Open the `state-deploy` and `evidence` containers in the Azure portal. Under **Access control (IAM)**, give the identity the storage roles in the table.
6. Put the client IDs, and the **object ID of the `idac-deploy` enterprise application**, into `environments/dev.json`. The object ID on the app registration page is a different number.

**Check:** each app registration must show no owners, no client secrets, no certificates, one federated credential, and one permission marked as granted.

**Do not mix the two ways.** Identities made by hand are not in the setup tool's records in `state-bootstrap`, so running `entra-iac bootstrap dev identities` afterwards would try to make them again, and stop. To go back to the setup tool:

1. Delete the two hand-made app registrations.
2. Run `entra-iac bootstrap dev identities --apply`. It makes new identities and writes their IDs into `environments/dev.json`.
3. Run `entra-iac bootstrap dev github --apply`, so the environments use the new client IDs.
4. If applications already exist, make the new `idac-deploy` their owner, as in section 11.
5. Merge `environments/dev.json` through a pull request.

## 9. GitHub environments

**What exists:** `dev-read` and `dev`. Both accept only the `main` branch, neither needs approval, and administrators cannot bypass their rules. Test and Prod have the same pair (section 13), except that `prod` needs approval.

**Why:** an identity trusts one environment, so limiting the environment limits who can use the identity.

**The quick way:** `entra-iac bootstrap dev github`, then again with `--apply`.

**By hand,** in the repository's **Settings** > **Environments**

1. Select **New environment** and enter the name.
2. Under **Deployment branches and tags**, choose **Selected branches and tags**, and add the branch `main`. Add nothing else.
3. Under **Environment variables**, add:

   | Variable | `dev-read` | `dev` |
   | --- | --- | --- |
   | `AZURE_TENANT_ID` | The Dev tenant ID | The Dev tenant ID |
   | `AZURE_CLIENT_ID` | Client ID of `idac-read` | Client ID of `idac-deploy` |
   | `STATE_STORAGE_ACCOUNT` | `stidacdevbae113fe` | `stidacdevbae113fe` |

4. Under **Deployment protection rules**, clear **Allow administrators to bypass configured protection rules**. For `prod` only, also select **Required reviewers** and add yourself. Leave **Prevent self-review** off, because you are the only reviewer. Then select **Save protection rules**.

These are variables, not secrets. There are no secrets to store.

**Check:** the client IDs must match `environments/dev.json`. A job refuses to sign in if they differ.

## 10. The sign-in test

**What exists:** a workflow that signs in as `idac-read` and tests what it can do. It passed in Dev on December 11, 2026.

**By hand:** on GitHub, open **Actions** > **Sign-in test** > **Run workflow**, and choose the environment.

**Check:** the log must show seven lines marked `PASS`:

- Signed in with no stored secret
- Can read applications, but cannot change one
- Can read state, but cannot write it
- Can add evidence, but cannot change it

## 11. The release pipeline

**What exists:** every merge to `main` starts the **Release** workflow. It runs in Dev, then Test, then Prod, and each tenant starts only after the one before it verified. In Prod, the deploy step waits for your approval.

| Release, December 11, 2026 | Dev | Test | Prod |
| --- | --- | --- | --- |
| Run 48847145404, before Test and Prod joined | Created `service-desk` | | |
| Run 48876564312 | No changes | Created `service-desk` | Created `service-desk` after your approval |
| Run 48885146846 | No changes | No changes | No changes, so there was nothing to approve |

| Step | Signs in as | Does |
| --- | --- | --- |
| Plan | `idac-read` | Works out the changes, checks them against the rules, and saves the plan to `evidence` |
| Deploy | `idac-deploy` | Skipped when there is nothing to do. Otherwise it plans again, stops if anything differs, records its start, and applies that exact plan |
| Verify | `idac-read` | Always runs. Nothing may be left to change, and the real application must have no secrets and no unexpected owner. A new application can take a moment to appear, so it looks again for about a minute |

Only one release runs in a tenant at a time. Others wait in a queue.

**To approve a Prod release:** first open the run's **prod / plan** job. Its last lines list every change. Then select **Review deployments** at the top of the run, tick **prod**, add a comment if you like, and select **Approve and deploy**. The deploy stops if its own plan differs from the one you read.

**By hand,** this is what the first release did in each tenant. Use the command line: registering in the portal also creates an enterprise application, which the pipeline never does.

1. Register the application, for this directory only:

   ```powershell
   $app = az ad app create --display-name service-desk --sign-in-audience AzureADMyOrg --query id -o tsv
   ```

2. Set its internal note to `idac:service-desk`:

   ```powershell
   '{"notes":"idac:service-desk"}' | Set-Content -Encoding ascii note.json
   az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$app" --headers "Content-Type=application/json" --body '@note.json'
   ```

3. Make the `idac-deploy` enterprise application the only owner. If you are listed as an owner, remove yourself:

   ```powershell
   az ad app owner add --id $app --owner-object-id <object ID of the idac-deploy enterprise application>
   az ad app owner list --id $app --query "[].displayName" -o tsv
   az ad app owner remove --id $app --owner-object-id (az ad signed-in-user show --query id -o tsv)
   ```

An application made by hand is not in Terraform's records, so the next release stops instead of making a second one. The [runbook](../runbooks/interrupted-release.md) explains how to hand it over to the pipeline.

**Check:** in each tenant's Entra admin center, `service-desk` exists once, has no secrets, certificates, or API permissions, and `idac-deploy` is its only owner. Under **Enterprise applications**, there is no `service-desk`. In each tenant's `evidence` container, the release left a plan under `plans/` and a start and finish record under `deployments/`.

## 12. Drills

✅ **Run in Dev on December 11, 2026, and all passed.** Each drill tries to break a control in Dev and passes only if the attempt is refused. None of them deploys anything.

**On GitHub,** open **Actions** > **Drills** > **Run workflow**. It shares the release queue, so it never runs during a release.

| Drill | Signs in as | Passes if |
| --- | --- | --- |
| Remove `service-desk`'s file, then plan | `idac-read` | The plan is refused, because applications can only be retired |
| Sign in to Prod | `idac-read` | Entra refuses |
| Use `idac-deploy` from the `dev-read` environment | `idac-read` | Entra refuses |
| Deploy with a plan that changed | `idac-deploy` | Refused before applying |
| Deploy with a plan 25 hours old | `idac-deploy` | Refused before applying |
| Deploy an older commit | `idac-deploy` | Refused, because a newer release already ran |
| Leave an application behind as an interrupted run would, then plan | Both | The plan refuses to create a duplicate, then accepts taking it over. The stand-in is deleted afterwards. This checks the plan only. **Finish an interrupted run**, below, does the whole recovery |

**Check:** each job's log ends with a line such as `3 of 3 drills passed`.

**From your computer**

| Drill | How | Passes if |
| --- | --- | --- |
| Run a job from another branch | Push a branch, start the **Drills** and **Release** workflows on it, then delete the branch | GitHub refuses the environments, and no job runs a single step |
| Start three releases at once | Run the **Release** workflow three times quickly | All three finish, one at a time, and none is cancelled |
| Lose the state file | Delete `deploy.tfstate` and copy its last version back, as below. Then run a release | The restored file matches the original, and the release finds nothing to change |
| Look for leaks | Search the public logs of a release that deployed and of one that did not, as below | Nothing is found |
| Finish an interrupted run | Make Dev's state forget `service-desk`, as below, and run a release. Then follow the [runbook](../runbooks/interrupted-release.md) | Dev refuses to make a second one, the runbook's pull request passes its checks, Dev takes over the same application, and removing the line again changes nothing |
| Fail a verification | In Dev, register an empty application and set its internal note to `idac:service-desk`, so two applications claim that key. Run a release. Then delete it and run a release again | Dev's verify fails, Test and Prod are skipped, and the second release passes everywhere |

**To lose and restore the state file,** first check that no release or drill is running. Then, signed in to the Dev tenant:

```powershell
az account set --subscription <Dev subscription ID>
$acct = 'stidacdevbae113fe'

# 1. Note the version and the checksum. The lease must say "available": no run holds the lock.
az storage blob show --account-name $acct --auth-mode login --container-name state-deploy --name deploy.tfstate --query "{version:versionId,md5:properties.contentSettings.contentMd5,lease:properties.lease.state}"

# 2. Delete the file. Versioning keeps the old version.
az storage blob delete --account-name $acct --auth-mode login --container-name state-deploy --name deploy.tfstate

# 3. Copy the version from step 1 back.
az storage blob copy start --account-name $acct --auth-mode login --destination-container state-deploy --destination-blob deploy.tfstate --source-uri "https://$acct.blob.core.windows.net/state-deploy/deploy.tfstate?versionid=<version from step 1>"
```

Run step 1 again. The checksum must match the first one. Then run the **Release** workflow.

**To finish an interrupted run,** first check that no release or drill is running, and note the state file's version as in step 1 above. Then, signed in to the Dev tenant:

```powershell
Push-Location <repository folder>\terraform\stacks\deploy
$env:ARM_USE_CLI = 'true'
terraform init -reconfigure "-backend-config=storage_account_name=stidacdevbae113fe" "-backend-config=tenant_id=bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
$addr = 'module.application[\"service-desk\"].azuread_application.this[0]'
terraform state show $addr   # Note the object_id
terraform state rm $addr     # Entra keeps the application. Only Terraform's record of it goes
Pop-Location
```

The backslashes before the quotes are needed in Windows PowerShell 5.1. Since Phase 2 the address ends in `this[0]`; when this drill was run, it ended in `this`. Run the **Release** workflow: Dev must stop with "an application with this key or name already exists". Then follow the runbook from step 1. Once the recovery release has verified, repeat the `Push-Location` and `terraform init -reconfigure` commands above, then run `terraform state show $addr`. Its `object_id` must match the one you noted. Finish with `Pop-Location`.

**To look for leaks,** open a release in **Actions**, download its logs, and search them for:

- the Dev subscription ID, and `service-desk`'s object ID and client ID, from **Entra admin center** > **App registrations**
- `eyJ` (the start of a token), `sig=` and `AccountKey` (storage access), `-----BEGIN` (a private key), `@barndogcorp` (a sign-in name), and `.onmicrosoft.com`

None of them should appear. The only IDs should be the tenant and client IDs already in this repository, and GitHub's own worker, step and temporary file IDs.

**Results, December 11, 2026**

| Drill | Result |
| --- | --- |
| Drills on GitHub | 8 of 8 passed, in run 48860083895. The first run, 48857674648, blocked the duplicate but gave the wrong message. See section 14 |
| Another branch | Every job in both runs was refused or skipped. None ran a step |
| Three releases | All succeeded, one after another: 19:40 to 19:41, 19:41 to 19:42, and 19:42 to 19:43 UTC |
| Lose the state file | The checksum matched after the restore, and the next release found no changes |
| Look for leaks | Nothing found in release 48847145404, which created `service-desk`, or in 48861549476, which found no changes. Later, nothing from any tenant was found in 48876564312, the first release to all three |
| Finish an interrupted run | Run 48901873588 stopped at Dev with "already exists", and Test and Prod were skipped. The runbook's pull request (#16) first failed its checks: see section 14. After the fix (#17), run 48904145018 took over `service-desk` in Dev and verified it, and the state held the same object ID as before. Removing the line (#18) left nothing to change, in run 48904767275 |
| Fail a verification | Run 48890697907: Dev's verify stopped with `expected one application, found 2`, and Test and Prod were skipped. After the stand-in was deleted, run 48890890461 passed in all three |

## 13. Test and Prod

✅ **Set up on December 11, 2026.** Sections 7 to 10 were repeated for each tenant, with `test` or `prod` in place of `dev`, and that tenant's ID and storage account from [Values used below](#values-used-below). The commands, names and checks are otherwise the same.

| Tenant | Setup | Sign-in test |
| --- | --- | --- |
| Test | `entra-iac bootstrap test storage`, then `identities`, then `github`, each previewed and then run with `--apply` | 7 of 7 passed, in run 48872090953 |
| Prod | The same, with `prod` | 7 of 7 passed, in run 48874883894 |

The setup only adds things. Prod's existing users and applications (section 4) were not touched.

**The one difference in Prod:** the `prod` environment needs your approval before the deploy step can start, and administrators cannot bypass it. See section 9, step 4.

**Check:**

- **Settings** > **Environments** lists six environments. Each accepts only `main`, and only `prod` has a required reviewer.
- The client IDs in `environments/test.json` and `environments/prod.json` match `idac-read` and `idac-deploy` in each tenant.

## 14. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| Signing in to Dev failed with `AADSTS90002` | The Dev and Prod tenant IDs written down first were not tenant IDs | Looked up each domain's real tenant. `entra-iac check-tenants` now checks this on every pull request |
| The sign-in test failed one check | It tried to delete an application that does not exist, so the answer said nothing about permission | It now tries to write to a real application without changing it |
| A removal rule missed some applications | Terraform addresses with a name in brackets were read wrongly | Fixed before release. A test found it |
| The first release stopped at the plan step | Terraform creates a missing state file even when it only plans, and `idac-read` may not write | The administrator's setup creates the first file. See section 7, step 6 |
| `prod` needed approval, but an administrator could skip it | GitHub lets administrators bypass an environment's rules unless that is turned off, and the setup did not turn it off | The setup now turns it off for every environment, and checks that GitHub kept the setting. Found before Prod was in the release |
| The runbook's recovery could not be merged | The Terraform test planned the real application files against an imitation provider, which cannot import, so a pull request adding `adoptObjectId` failed the required check | The test now plans sample files of its own. Found when the recovery was done for real |
| A drill's duplicate gave an unhelpful message | Terraform found the duplicate first and stopped, before the pipeline's own check, so the log said only that the plan failed | The pipeline now recognizes Terraform's error and points to the runbook. The duplicate was blocked either way |

## 15. How to remove it all

Do this only to start again. For one environment:

1. Make sure no release or drill is running. Then, in **Actions**, open the **Release** and **Drills** workflows, and choose **...** > **Disable workflow** on each.
2. In the Entra admin center, delete the `idac-read` and `idac-deploy` app registrations. This removes their trust in GitHub, so nothing can sign in as them. Deleting a GitHub environment is not enough: a workflow that names a missing environment creates it again, without its protection, and Entra would still trust it.
3. Delete the `service-desk` app registration. All three can be restored for 30 days.
4. In the repository's **Settings** > **Environments**, delete `dev` and `dev-read`.
5. In the Azure portal, open the `evidence` container > **Access policy**, and delete the retention policy, so nothing stops the records being deleted.
6. Delete the resource group `rg-idac-dev`.
7. Remove `deployObjectId` and `clientIds` from `environments/dev.json` through a pull request. Turn the workflows back on before setting up again.

The tenant, its domain, and its accounts are not affected.
