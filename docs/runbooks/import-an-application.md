# Bring an existing application under the pipeline

Use this when an application already exists in a tenant and the pipeline should manage it from now on, for example one an administrator registered by hand. If a release created it and then lost track of it, use [An interrupted release](interrupted-release.md) instead, which needs fewer steps.

The pipeline takes over only an application that an administrator has prepared. Its plan refuses anything else, and `idac-deploy` cannot change an application it does not own.

## What can be taken over

- **It was made after December 10, 2026.** The tenant's rule against client secrets covers only applications made after that date. Once the pipeline owned an older one, nothing would stop a secret being added to it, so the plan refuses it. Leave older applications unmanaged.
- **It has no app management policy of its own,** and neither has its enterprise application. A policy assigned to one application overrides the tenant's rule for it.
- It is not on the protected list in `policies/protected-objects.json`, and it is not one of the pipeline's own identities, `idac-read` or `idac-deploy`.
- Neither the application nor its enterprise application has a client secret, certificate, or federated credential. Anything that signs in with one would stop working when it is removed, so move it to another sign-in method first, or leave this application alone.

The pipeline then makes the application match its file. Its name becomes the key and its description the purpose. It accepts accounts from this tenant only, its redirect addresses become the ones the file lists for that tenant, and `idac-deploy` becomes its only owner. Anything the file does not list, such as other redirect addresses, is removed.

## Steps

The commands for steps 2 to 5 are in the next section. Run them as an administrator signed in to that tenant with `az login`.

1. Choose a key: lowercase letters, numbers, and hyphens, starting with a letter. It must not start with `idac-` or `drill-`.
2. Check the conditions above: when the application was made, and that it has no policy of its own.
3. Make `idac-deploy` the only owner of the application, and of its enterprise application if it has one. Add `idac-deploy` with the commands: the admin center's owner list offers people, not applications. Remove the other owners in the admin center or with the commands.
4. Set its internal note to `idac:` followed by the key, such as `idac:hr-portal`.
5. Note its object ID, not its client ID. The admin center shows it under **App registrations** > the application > **Overview**.
6. In a pull request, add `applications/<key>.json`. For this tenant only, add `"adoptObjectId": "<object ID>"`. A tenant without `adoptObjectId` gets a new application. If the application also exists in another tenant, prepare it there as well and add that tenant's object ID.
7. Merge the pull request. Then open the **Release** run and read the plan for that tenant. It must say `adopt`, followed by the fields it will change. It also names `prevent_duplicate_names`, a setting Terraform keeps for itself, which is not a change to the application. Dev and Test continue on their own once their plan passes; for Prod, read its plan before approving. The plan refuses if:
   - the application was made on or before December 10, 2026;
   - an owner or the note is wrong;
   - the application or its enterprise application has a secret, certificate, or outside trust;
   - `idac-deploy` is not the only owner of its enterprise application;
   - the object is protected.

   To see a plan before merging, make one from your computer, as in section 6 of the [Phase 1 guide](../phases/phase-1-guide.md#6-the-first-approved-edit-and-a-queue-behind-it).
8. Once the release is verified, remove `adoptObjectId` in another pull request. Leaving it does no harm.

## Commands

`$deploy` is `deployObjectId` from `environments/<environment>.json`.

```powershell
$app = '<object ID>'
$deploy = '<deployObjectId>'

# Step 2: when it was made (it must be after 2026-12-10), and its own policies (there must be none)
az ad app show --id $app --query createdDateTime -o tsv
az rest --method GET --uri "https://graph.microsoft.com/v1.0/applications/$app/appManagementPolicies" --query "value[].displayName"

# Its enterprise application. The first command fails if it has none; then skip every line that uses $sp.
$sp = az ad sp show --id (az ad app show --id $app --query appId -o tsv) --query id -o tsv
az rest --method GET --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appManagementPolicies" --query "value[].displayName"

# Step 3: owners of the application
az ad app owner add --id $app --owner-object-id $deploy
az ad app owner list --id $app --query "[].{name:displayName, objectId:id}" -o table
az ad app owner remove --id $app --owner-object-id <each other owner's id>

# Step 3: owners of its enterprise application
"{`"@odata.id`":`"https://graph.microsoft.com/v1.0/directoryObjects/$deploy`"}" | Set-Content -Encoding ascii owner.json
az rest --method POST --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/owners/`$ref" --headers "Content-Type=application/json" --body '@owner.json'
az ad sp owner list --id $sp --query "[].{name:displayName, objectId:id}" -o table
az rest --method DELETE --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/owners/<each other owner's id>/`$ref"

# Step 4: its note
'{"notes":"idac:<key>"}' | Set-Content -Encoding ascii note.json
az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/$app" --headers "Content-Type=application/json" --body '@note.json'
```

Check that both owner lists show only `idac-deploy`, and that both policy lists are empty.
