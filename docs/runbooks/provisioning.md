# Provisioning: connect, replace the secret, and recover

Entra keeps `service-desk-scim`'s accounts in the sample app in step with who is given access, over SCIM. Each tenant has its own endpoint and its own secret, which only Entra holds. The pipeline makes, maps, tests, and starts the job, but never saves the connection: an administrator does that with `entra-iac bootstrap <env> provisioning`. The [Phase 5 guide](../phases/phase-5-guide.md) explains each part, and shows each step by hand.

Run every command as an administrator of that tenant. After any of them, set the Azure CLI's default subscription back to the one you work in: the setup leaves it on the tenant it ran in.

## Turn provisioning on in a tenant

1. `entra-iac bootstrap <env> sample-app --apply`. It moves the app to the image of the last commit that changed it. An image older than `29d085f` cannot be connected.
2. `entra-iac bootstrap <env> provisioning --apply`. It makes the secret, tests it with the app and with Entra, and only then saves it, with the scope and the deletion limit.
3. In a pull request, add the endpoint to the tenant's entry in `applications/service-desk-scim.json`: `"provisioning": "<address>/scim"`. Its release makes the job, sends the file's attributes and no groups, tests the connection, and starts the job. In Prod, you approve the deploy.
4. Give a user access to `service-desk-scim`. Their account appears in the app at the next cycle, which can take up to 40 minutes.

**Check:** verify reads `provisions only users given access, sending 8 attributes and no groups, matched on userName; its job runs (PT40M) and stops above 2 deletions`, and `<address>/scim` shows the account counted.

## Replace the secret

Do this if the secret might be known to someone, or after a connection test fails more than once: `entra-iac bootstrap <env> provisioning --apply --new-secret`.

Nothing else is needed. The running job uses the new secret from its next token. For some seconds Entra may still use the old one, so a cycle that starts then fails, and is tried again later. Every token the app issued under the old secret is refused at once.

## A release stops at the connection test

Deploy says the connection test `failed` or `did not finish`, `so the job was not started`. The job stays paused or unmade, and the release stops before the next tenant.

1. Open `<address>/scim`. If it does not answer, the app is down: fix that first.
2. `entra-iac bootstrap <env> provisioning --apply`. If a setting is missing or different, it sets them all again, with a new secret. If none is, it only tests the saved connection, and changes nothing. If that test passes, the failure was temporary: go to step 4.
3. If it says the test failed, run `entra-iac bootstrap <env> provisioning --apply --new-secret`.
4. Start the release again: **Actions > Release > Run workflow**, on `main`. Deploy tests the connection, and starts the job only if it passes.

## The job is paused or stopped

If the file names the tenant's endpoint, the next release starts the job again after testing the connection. To start one without a change, start a release by hand, as above.

By hand: **Enterprise apps > service-desk-scim > Provisioning**, select **Test connection**, and only if it passes, **Start provisioning**.

## The job is in quarantine

Verify stops with `its provisioning job is in quarantine`. Entra stopped the job after repeated failures, or because a cycle would have removed more than 2 accounts, and it retries less and less often by itself.

1. Find the reason. With `$base` from section 5's check in the [Phase 5 guide](../phases/phase-5-guide.md#5-what-the-pipeline-does): `az rest --url "$base/jobs" --query "value[].status.quarantine"`. It shows `[]` when the job is not in quarantine.
2. Fix the cause. A broken connection: see above. Too many removals: check that they were meant. Give the access back if not, or allow them. See Microsoft's [accidental deletions](https://learn.microsoft.com/en-us/entra/identity/app-provisioning/accidental-deletions).
3. Select **Restart provisioning**, then start a release to check it.

## Turn provisioning off in a tenant

1. In a pull request, remove the tenant's `"provisioning"` entry. Its release pauses the job. The accounts stay in the app as they are.
2. To close the endpoint as well, remove the app's two connection settings. It then answers `404`, and every token is refused:

   ```powershell
   az containerapp update --name service-desk --resource-group rg-idac-<env>-sample --remove-env-vars IDAC_SCIM_CLIENT IDAC_SCIM_SECRET_HASH --output none
   ```

The job and the saved settings stay in Entra. To connect again, start at the top. The setup makes a new secret.

## Never do this

- **Never save part of the settings through Graph.** Each save replaces them all, and a setting left out is lost, the secret included. Use the setup script. To rebuild without it, follow section 4 of the [Phase 5 guide](../phases/phase-5-guide.md#4-how-entra-signs-in-to-it), which enters every setting in the admin center at once.
- **Never turn on provisioning for everyone in the tenant, or for groups.** A release stops if everyone is in scope, and turns groups off again.
- **Never put the secret anywhere,** not even to test it. If you need a token for a test, use the drill in the [Phase 5 guide](../phases/phase-5-guide.md#5-what-the-pipeline-does), which makes its own secrets and replaces them at the end.
