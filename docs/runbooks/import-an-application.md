# Bring an existing application under the pipeline

Use this when an application already exists in a tenant and the pipeline should manage it from now on, for example one an administrator registered by hand. If a release created it and then lost track of it, use [An interrupted release](interrupted-release.md) instead, which needs fewer steps.

The pipeline takes over only an application that an administrator has prepared. Its plan refuses anything else, and `idac-deploy` cannot change an application it does not own.

## Before you start

- It must not be on the protected list in `policies/protected-objects.json`, and it must not be one of the pipeline's own identities, `idac-read` or `idac-deploy`.
- Neither the application nor its enterprise application may have a client secret, certificate, or federated credential. Anything that signs in with one would stop working when it is removed, so move it to another sign-in method first, or leave this application alone.
- The pipeline makes the application match its file. Its name becomes the key and its description the purpose. It accepts accounts from this tenant only, its redirect addresses become the ones the file lists for that tenant, and `idac-deploy` becomes its only owner. Anything the file does not list, such as other redirect addresses, is removed.

## Steps

1. Choose a key: lowercase letters, numbers, and hyphens, starting with a letter. It must not start with `idac-` or `drill-`.
2. In that tenant's Entra admin center, open **App registrations** and select the application:
   1. Under **Owners**, add `idac-deploy`, then remove every other owner.
   2. Under **Branding & properties**, set **Internal notes** to `idac:` followed by the key, such as `idac:hr-portal`, and select **Save**.
   3. Under **Overview**, copy the **Object ID**, not the client ID.
3. If it has an enterprise application, open **Enterprise applications**, search for the application's client ID, and select it. Under **Owners**, add `idac-deploy`, then remove every other owner.
4. In a pull request, add `applications/<key>.json`. For this tenant only, add `"adoptObjectId": "<object ID>"`. A tenant without `adoptObjectId` gets a new application. If the application also exists in another tenant, prepare it there as well and add that tenant's object ID.
5. Read the plan for that tenant. It must say `adopt`, followed by the fields it will change. It also names `prevent_duplicate_names`, a setting Terraform keeps for itself, which is not a change to the application. The plan refuses if:
   - an owner or the note is wrong;
   - the application or its enterprise application has a secret, certificate, or outside trust;
   - `idac-deploy` is not the only owner of its enterprise application;
   - the object is protected.
6. Merge. In Prod, read the plan again before approving.
7. Once the release is verified, remove `adoptObjectId` in another pull request. Leaving it does no harm.

## Steps 2 and 3 from the command line

Sign in to that tenant first with `az login`. `$deploy` is `deployObjectId` from `environments/<environment>.json`.

```powershell
$app = '<object ID>'
$deploy = '<deployObjectId>'

# Owners of the application
az ad app owner add --id $app --owner-object-id $deploy
az ad app owner list --id $app --query "[].{name:displayName, id:id}" -o table
az ad app owner remove --id $app --owner-object-id <each other owner's id>

# Its note
'{"notes":"idac:<key>"}' | Set-Content -Encoding ascii note.json
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$app" --headers "Content-Type=application/json" --body '@note.json'

# Owners of its enterprise application. The first command fails if it has none; then stop here.
$sp = az ad sp show --id (az ad app show --id $app --query appId -o tsv) --query id -o tsv
"{`"@odata.id`":`"https://graph.microsoft.com/v1.0/directoryObjects/$deploy`"}" | Set-Content -Encoding ascii owner.json
az rest --method POST --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/owners/`$ref" --headers "Content-Type=application/json" --body '@owner.json'
az ad sp owner list --id $sp --query "[].{name:displayName, id:id}" -o table
az rest --method DELETE --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/owners/<each other owner's id>/`$ref"
```

Check that each owner list shows only `idac-deploy`.
