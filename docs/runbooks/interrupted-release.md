# An interrupted release

Use this when a release stops with **"an application with this key or name already exists"**, or when Terraform says the state is locked.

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

## The state is locked

First make sure no release is running in that tenant. An administrator can then release the lock:

1. Find the lock ID in the evidence file named in the failed run.
2. In the Azure portal, open the tenant's storage account, then the `state-deploy` container.
3. Select `deploy.tfstate`, then **Break lease**.

The next release plans again from the real state of the tenant, so nothing else needs repair.

## Never do this

- Do not cancel a deploy job that is running. Let it finish or fail.
- Do not edit the state file by hand.
