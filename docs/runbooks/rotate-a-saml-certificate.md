# Rotate a SAML signing certificate

Entra signs each SAML answer with the certificate an application's file marks active. The tenant's rule allows a certificate to last a year at most, so each one has to be replaced before it expires. Verify warns 60, 30 and 7 days before, and fails once the active one has expired.

Never replace the only active certificate in one step. The service that receives the answers has to trust the new certificate before Entra signs with it, or sign-ins fail in between.

## The normal way: three pull requests

1. **Add the new certificate.** In the application's file, add a second entry to `signingCertificates`, with a new name, an end date less than a year away, and `"active": false`. Its release makes the certificate in each tenant. Nothing changes for people signing in. For `saml-demo`, its check reports that the page does not trust the new certificate yet.
2. **Make the service trust it.** In each tenant, download the new certificate from the admin center: **Enterprise applications** > the application > **Single sign-on** > **SAML Certificates**, the inactive one > **Certificate (Base64)**. Upload it to the service. For `saml-demo`, the service is the sample app's SAML page, and nothing needs downloading: run `entra-iac bootstrap <env> sample-app --apply` in each tenant, which sets the page to trust every certificate `saml-demo` has, and check that `<address>/saml` lists both thumbprints. If the service trusts only one certificate at a time, do this in step 3 instead, straight after the release, and expect sign-ins to fail for those few minutes.
3. **Switch.** In a second pull request, set the new entry's `active` to `true` and the old one's to `false`. Its release makes the new certificate active in each tenant: the deploy job sets it, reads it back, and verify checks it. Sign in to the service in each tenant, and confirm it works. For `saml-demo`, the release also stops in any tenant whose page does not trust the new certificate yet, before the next tenant.
4. **Remove the old one.** In a third pull request, delete the old entry from the file, and list its removal in `policies/approved-removals.json` for each tenant:

   ```json
   {
     "environment": "<dev, test or prod>",
     "stack": "deploy",
     "address": "module.application[\"<key>\"].azuread_service_principal_token_signing_certificate.this[\"<old name>\"]",
     "objectId": "<the old certificate's key ID>",
     "action": "delete",
     "reason": "Replaced by <new name>",
     "expires": "<a date within a few days>"
   }
   ```

   The key ID is the one Terraform records for the certificate: the `keyId` of its `Verify` credential on the enterprise application, named `CN=<key>-<old name>`. Neither the plan nor the admin center shows it, but the command under **Check** lists it, in each tenant. Its release deletes the old certificate, with all three of its credentials. Remove the approvals in a later pull request. For `saml-demo`, run the bootstrap of step 2 again, so the page stops trusting the old certificate.

## If sign-in fails after the switch

The old certificate is still there until step 4, so switch back: set the old entry's `active` to `true` and the new one's to `false`, and release. In an emergency, an administrator can switch back in the admin center: **Single sign-on** > **SAML Certificates** > the old certificate > **Make certificate active**. Then correct the file to match, or the next release switches again.

## Check

```powershell
$sp = az ad sp list --filter "appId eq '<client ID>'" --query "[0].id" -o tsv
az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp?`$select=preferredTokenSigningKeyThumbprint,keyCredentials" --query "{active:preferredTokenSigningKeyThumbprint, certificates:keyCredentials[?usage=='Verify'].{name:displayName, keyId:keyId, ends:endDateTime}}"
```
