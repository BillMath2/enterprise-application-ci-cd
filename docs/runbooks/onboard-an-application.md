# Onboard an application

Use this when an application's owners ask for it to be made in Entra. They ask with an issue, and the identity team turns the issue into an application file. From then on it is an ordinary change: a pull request, its checks, and one release through Dev, Test, and Prod.

## Steps

1. **The owners ask.** They open an issue with the **Onboard an application** form. Each field fills one part of the file (see [the table below](#from-the-form-to-the-file)). The repository is public, so the form asks for team names, never people, and for no secrets.
2. **Review the request** with the owners, in the issue:
   - **Least privilege.** Each Graph permission is on `policies/permission-allowlist.json`, is not blocked, and is the least that works. A delegated permission is preferred to an application permission when the application acts for a signed-in person. Each has a reason and a review date within a year.
   - **Addresses.** Each tenant has its own, they use https, and no other application or tenant uses them. CI checks these too.
   - **Where it comes from.** OIDC is only for an application we register. SAML is only for one made from Microsoft's gallery or non-gallery template, and provisioning only for one from the non-gallery template. A gallery template that is new here has its settings recorded in `terraform/modules/application/templates.json` first.
3. **Write the file.** In a pull request, add `applications/<key>.json` from the issue, with `"lifecycle": "active"`. For SAML, add a `signingCertificates` entry: a name, an end date less than a year away, and `"active": true`. Write `Closes #<issue>` in the pull request, so that the issue closes when it merges.
4. **Merge it** once CI passes. The release makes the application in Dev, then Test, then Prod. Approve Prod's deploy, and, if it asks for Graph permissions, the consent job in Test and Prod.
5. **Finish by hand, in each tenant.** The pipeline gives nobody access, and it does not hold the owners' settings. These are the administrator's steps:

   | Step | For |
   | --- | --- |
   | **Give access** to the people or groups the business owner named: **Enterprise applications** > the application > **Users and groups**. From Phase 7, an access package does this instead | Every application |
   | **Give the technical owner its sign-in settings:** the tenant ID and client ID for OIDC, or the federation metadata address for SAML. `verify` prints the IDs | An application people sign in to |
   | **Make the service trust the signing certificate,** as in step 2 of [Rotate a SAML certificate](rotate-a-saml-certificate.md) | SAML |
   | **Connect provisioning,** as in [Provisioning](provisioning.md#turn-provisioning-on-in-a-tenant). Then add the endpoint to that tenant's entry in another pull request | Each tenant that provisions accounts |
   | **Sign in by hand,** once as someone given access, who gets in, and once as someone without, who is refused | An application people sign in to |

6. **Close the loop.** Comment on the issue with the release's link, and with what is still to do in each tenant.

## From the form to the file

| Form field | In `applications/<key>.json` |
| --- | --- |
| Application key | `key`, and the file's name |
| Purpose | `purpose` |
| Business owner, Technical owner | `businessOwner`, `technicalOwner`: team names |
| Where the application comes from | `createdFrom`: `registration`, `gallery`, or `nonGallery` |
| Gallery template ID | `templateId` |
| How people sign in | `signOn.mode`: `oidc` or `saml`. Left out when nobody signs in to it |
| Roles | `roles` |
| Redirect addresses | `environments.<tenant>.redirectUris` |
| SAML identifier | `environments.<tenant>.entityId` |
| SAML sign-on address | `environments.<tenant>.signOnUrl` |
| Microsoft Graph permissions | `graphPermissions`: one entry for each line, with `value`, `type`, `justification` and `reviewBy` |
| Account provisioning | `provisioning.users`, the attributes the application keeps, agreed with the technical owner. Then `environments.<tenant>.provisioning`, once that tenant is connected (step 5) |
| How to check that it works | `checks`: a script in `checks/<key>/` |

Fields the form does not ask for come from the identity team: `lifecycle`, `signingCertificates`, and, for an application the sample app hosts, `managedIdentity`.
