# An interrupted release

Use this when a release stops with **"an application with this key or name already exists"** or **"a run left a half-made application from a template"**, when its deploy step fails because an enterprise application **"already exists"**, or when Terraform says the state is locked.

## An application already exists

A run probably created the application and then stopped before saving its ID. Do not delete it or rename the manifest.

1. In the Entra admin center for that tenant, open **App registrations** and find the application by name.
2. Check that **Notes** says `idac:` followed by the manifest's key, and that `idac-deploy` is the only owner. If either is wrong, the pipeline did not create this application. Stop and find out where it came from. If the pipeline should manage it anyway, follow [Bring an existing application under the pipeline](import-an-application.md).
3. Copy its **Object ID**, not its client ID.
4. Add it to the manifest for that environment only:

   ```json
   "environments": {
     "dev": { "adoptObjectId": "<object ID>" },
     "test": {},
     "prod": {}
   }
   ```

5. Merge the change through a pull request. The plan should say `adopt`, not `create`. It also names `prevent_duplicate_names`, a setting Terraform keeps for itself. That is not a change to the application.
6. Once the release is verified, remove the line in another pull request. Leaving it does no harm.

## An enterprise application already exists

The deploy step fails with "A resource with the ID ... already exists - to be managed via Terraform this resource needs to be imported into the State", for `azuread_service_principal`. A run made the enterprise application of an application Terraform already records, such as `service-desk`, then stopped before saving its ID. The plan cannot see this: it fails only when the release tries to make the enterprise application again. Applications made from a template, and applications being taken over, do not hit this, because Terraform takes over their enterprise application anyway.

1. Find the enterprise application, and check it, with the application's client ID:

   ```powershell
   az ad sp list --filter "appId eq '<client ID>'" --query "[].{name:displayName, enterprise:id, notes:notes}" -o table
   az ad sp owner list --id <enterprise application object ID> --query "[].id" -o tsv
   az rest --method GET --uri "https://graph.microsoft.com/v1.0/servicePrincipals/<enterprise application object ID>?`$select=passwordCredentials,keyCredentials" --query "{secrets:length(passwordCredentials), certificates:length(keyCredentials)}"
   ```

2. There must be exactly one. Its notes must say `idac:` followed by the key, its only owner must be `idac-deploy`'s object ID, and it must have no secret and no certificate. If any of that is wrong, the pipeline did not make it. Stop and find out where it came from.
3. Copy the **application's** object ID, from **App registrations**, not the enterprise application's.
4. Add it to the manifest as `adoptObjectId`, for that environment only, as in the first section. The application is already in Terraform's records, so nothing is imported. The setting only lets Terraform take over the enterprise application that exists.
5. Merge the change through a pull request. The plan says `create` for the enterprise application, although the provider takes over the existing one instead of making another.
6. Once the release is verified, check that the enterprise application ID it prints is the one from step 1. Then remove the line in another pull request. Its plan shows only `use_existing` changing on the enterprise application, which changes nothing in Entra.

## A half-made application from a template

Terraform makes an application from a template in two steps. It first makes the application, and its enterprise application, under a temporary name that starts with `TERRAFORM_INSTANTIATE_`. Then it gives the application its real name, its note, and its settings. A run that stopped between the two leaves the pair behind under the temporary name. The pipeline cannot tell which file it was for, so it refuses to make any new application in that tenant until an administrator removes it.

1. In the Entra admin center for that tenant, open **App registrations** > **All applications** and search for `TERRAFORM_INSTANTIATE_`.
2. Check that `idac-deploy` is its owner, and that it was created around the time of the failed release. If either is wrong, the pipeline did not make it. Stop and find out where it came from.
3. Delete its enterprise application, then the application. Nothing uses them yet. From the command line:

   ```powershell
   az ad app list --filter "startswith(displayName,'TERRAFORM_INSTANTIATE_')" --query "[].{name:displayName, objectId:id, created:createdDateTime}" -o table
   az ad sp list --filter "startswith(displayName,'TERRAFORM_INSTANTIATE_')" --query "[].{name:displayName, objectId:id}" -o table
   az ad sp delete --id <enterprise application object ID>
   az ad app delete --id <application object ID>
   ```

4. Run the release again. It makes the application from the start.

The **Drills** workflow makes a pair like this on purpose, named `TERRAFORM_INSTANTIATE_drill-` followed by eight random characters, and deletes it at the end. If a drill run says an administrator must delete it, remove it the same way.

## The state is locked

First make sure no release is running in that tenant. An administrator can then release the lock:

1. Find the lock ID in the evidence file named in the failed run.
2. In the Azure portal, open the tenant's storage account, then the `state-deploy` container.
3. Select `deploy.tfstate`, then **Break lease**.

The next release plans again from the real state of the tenant, so nothing else needs repair.

## Never do this

- Do not cancel a deploy job that is running. Let it finish or fail.
- Do not edit the state file by hand.
