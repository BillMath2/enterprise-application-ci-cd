# Revoke a Microsoft Graph permission

Use this to take a Graph permission away from an application the pipeline manages. The normal way is through the pipeline. The by-hand way is for an emergency, when the permission must go before a release can run.

Either way, a token the application already holds keeps working until it expires, which is usually within about an hour. Judge a revocation by a call made with a new token, not by reading a token.

## The normal way

1. In a pull request, remove the permission from `graphPermissions` in `applications/<key>.json`. Terraform stops the application asking for it, and the consent job revokes the grant.
2. Merge it. In each tenant, the plan job's summary lists `revoke <key>: <permission> (<type>)` under **Grants planned**.
3. In Test and Prod, read that summary, then approve the **consent** job. Dev needs no approval.
4. The consent job revokes the grant, records the request and Entra's answer in evidence, and reads the grants back. Verify reads them again, and fails if the grant is still there.
5. If the application has its own checks, they show what it can do now. `service-desk`'s check fails until the sample app's call is refused.

## In an emergency, by hand

Sign in as the tenant's administrator. These commands are for PowerShell; replace anything in `<angle brackets>`.

1. Find the application's enterprise application, which holds its grants:

   ```powershell
   az ad sp list --filter "appId eq '<client ID>'" --query "[].{name:displayName, enterprise:id}" -o table
   ```

2. For an **application** permission, list its grants. Microsoft Graph's own ID for each permission is in `terraform/modules/application/graph-permissions.json`.

   ```powershell
   az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/<enterprise ID>/appRoleAssignments" --query "value[].{assignment:id, permission:appRoleId, api:resourceDisplayName}" -o table
   ```

   Then delete the one to remove:

   ```powershell
   az rest --method DELETE --url "https://graph.microsoft.com/v1.0/servicePrincipals/<enterprise ID>/appRoleAssignments/<assignment>"
   ```

3. For a **delegated** permission, list its grant. All its delegated permissions share one grant:

   ```powershell
   az rest --method GET --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=clientId eq '<enterprise ID>'" --query "value[].{grant:id, consent:consentType, permissions:scope}" -o table
   ```

   **If other permissions remain,** write the list back without the one to remove:

   ```powershell
   '{"scope": "<the permissions to keep, separated by spaces>"}' | Out-File body.json -Encoding ascii
   az rest --method PATCH --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/<grant>" --headers "Content-Type=application/json" --body "@body.json"
   ```

   **Only if it was the last one,** delete the grant instead:

   ```powershell
   az rest --method DELETE --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/<grant>"
   ```

   In the admin center, the same grants are under **Enterprise applications** > the application > **Security** > **Permissions**.

4. Remove the permission from the application's file in a pull request straight away. Otherwise the next release grants it again.

## Check that it is gone

- Run only the listing commands from steps 2 and 3 again, the ones with `--method GET`. The permission must not be listed.
- For `service-desk`, ask the sample app in that tenant. Its address is in `checks/service-desk/addresses.json`, and it gets a new token for every call:

  ```powershell
  Invoke-RestMethod "<address>/graph-access"
  ```

  A revoked `User.Read.All` shows `"users": "refused"`.
