# An interrupted release

Use this when a release stops with **"an application with this key or name already exists"** or **"a run left a half-made application from a template"**, or when Terraform says the state is locked.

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

## A half-made application from a template

Terraform makes an application from a template in two steps. It first makes the application, and its enterprise application, under a temporary name that starts with `TERRAFORM_INSTANTIATE_`. Then it gives the application its real name, its note, and its settings. A run that stopped between the two leaves the pair behind under the temporary name. The pipeline cannot tell which file it was for, so it refuses to make any new application in that tenant until an administrator removes it.

1. In the Entra admin center for that tenant, open **App registrations** > **All applications** and search for `TERRAFORM_INSTANTIATE_`.
2. Check that `idac-deploy` is its owner, and that it was created around the time of the failed release. If either is wrong, the pipeline did not make it. Stop and find out where it came from.
3. Delete its enterprise application, then the application. Nothing uses them yet. From the command line:

   ```powershell
   az ad app list --filter "startswith(displayName,'TERRAFORM_INSTANTIATE_')" --query "[].{name:displayName, id:id, created:createdDateTime}" -o table
   az ad sp list --filter "startswith(displayName,'TERRAFORM_INSTANTIATE_')" --query "[].{name:displayName, id:id}" -o table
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
