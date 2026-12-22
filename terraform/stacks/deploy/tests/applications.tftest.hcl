# Runs against an imitation provider, so it needs no sign-in and creates nothing.

mock_provider "azuread" {
  # The imitation invents random values, but an enterprise application needs a real-looking
  # client ID for its application.
  mock_resource "azuread_application" {
    defaults = {
      client_id = "00000000-0000-0000-0000-0000000000c1"
      # A trust is attached to the application by this ID, which has a fixed form.
      id = "/applications/00000000-0000-0000-0000-0000000000a1"
    }
  }

  # A signing certificate is attached to the enterprise application by this ID, likewise.
  mock_resource "azuread_service_principal" {
    defaults = {
      id = "/servicePrincipals/00000000-0000-0000-0000-0000000000b1"
    }
  }
}

variables {
  environment      = "dev"
  tenant_id        = "00000000-0000-0000-0000-00000000000d"
  deploy_object_id = "00000000-0000-0000-0000-0000000000dd"

  # Sample files, not the real ones. The imitation provider cannot import, so a real manifest
  # that takes over a left-behind application would otherwise fail this test. The real
  # manifests are checked by the schema and guardrail tests, and by every release's plan.
  manifests = "tests/manifests"
}

run "every_active_or_retiring_manifest_becomes_one_application" {
  command = plan

  assert {
    condition     = keys(module.application) == ["retiring-app", "sample-app", "sample-custom", "sample-gallery"]
    error_message = "The applications do not match the manifests."
  }
}

run "the_pipeline_is_the_only_owner" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key          = "example"
      purpose      = "Example application"
      createdFrom  = "registration"
      environments = { dev = { redirectUris = ["https://example.com/signin"] } }
    }
  }

  assert {
    condition     = azuread_application.this[0].owners == toset(["00000000-0000-0000-0000-0000000000dd"])
    error_message = "Only idac-deploy may own a managed application."
  }

  assert {
    condition     = azuread_application.this[0].sign_in_audience == "AzureADMyOrg" && length(azuread_application.this[0].password) == 0
    error_message = "The application must be single-tenant and have no password."
  }

  assert {
    condition     = azuread_application.this[0].notes == "idac:example"
    error_message = "The key must be written to the application."
  }

  assert {
    condition = (
      azuread_service_principal.this.owners == toset(["00000000-0000-0000-0000-0000000000dd"]) &&
      azuread_service_principal.this.app_role_assignment_required &&
      azuread_service_principal.this.notes == "idac:example"
    )
    error_message = "Its enterprise application must be owned by idac-deploy alone, and closed until access is given."
  }

  assert {
    condition     = !azuread_service_principal.this.use_existing && azuread_service_principal.this.tags == toset(["WindowsAzureActiveDirectoryIntegratedApp"])
    error_message = "A registered application's enterprise application must be made, and listed under Enterprise applications."
  }

  assert {
    condition     = length(azuread_application.this[0].required_resource_access) == 0 && length(azuread_application_federated_identity_credential.managed_identity) == 0
    error_message = "An application whose file asks for nothing must ask for no permission and trust no one."
  }
}

run "an_application_asks_for_what_its_file_lists_and_trusts_only_its_managed_identity" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key         = "example"
      purpose     = "Example application"
      createdFrom = "registration"
      graphPermissions = [
        { value = "User.Read.All", type = "application", justification = "Look up the requester", reviewBy = "2027-06-30" },
        { value = "User.Read", type = "delegated", justification = "Read the signed-in user", reviewBy = "2027-06-30" },
      ]
      environments = {
        dev  = { managedIdentity = "00000000-0000-0000-0000-0000000000ee" }
        test = { managedIdentity = "00000000-0000-0000-0000-0000000000ff" }
      }
    }
  }

  # Microsoft Graph's own IDs: an application permission is an app role, a delegated one a scope.
  assert {
    condition = (
      one(azuread_application.this[0].required_resource_access).resource_app_id == "00000003-0000-0000-c000-000000000000" &&
      one(azuread_application.this[0].required_resource_access).resource_access == tolist([
        { id = "df021288-bdef-4463-88db-98f22de89214", type = "Role" },
        { id = "e1fe6dd8-ba31-4d61-89e7-88639da4683d", type = "Scope" },
      ])
    )
    error_message = "The application must ask Microsoft Graph for exactly the permissions its file lists."
  }

  assert {
    condition = (
      azuread_application_federated_identity_credential.managed_identity[0].issuer == "https://login.microsoftonline.com/00000000-0000-0000-0000-00000000000d/v2.0" &&
      azuread_application_federated_identity_credential.managed_identity[0].subject == "00000000-0000-0000-0000-0000000000ee" &&
      toset(azuread_application_federated_identity_credential.managed_identity[0].audiences) == toset(["api://AzureADTokenExchange"])
    )
    error_message = "The application must trust only this tenant's managed identity named in its file."
  }
}

run "an_application_from_a_template_takes_over_the_enterprise_application_it_comes_with" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key          = "example"
      purpose      = "Example application"
      createdFrom  = "nonGallery"
      environments = { dev = {} }
    }
  }

  assert {
    condition     = azuread_application.from_template[0].template_id == "8adf8e6e-67b2-4cf2-a259-e3dc5476c621"
    error_message = "A non-gallery application must be made from Microsoft's Custom template."
  }

  assert {
    condition = (
      azuread_service_principal.this.use_existing &&
      azuread_service_principal.this.owners == toset(["00000000-0000-0000-0000-0000000000dd"]) &&
      azuread_service_principal.this.app_role_assignment_required
    )
    error_message = "The template's enterprise application must be taken over, owned by idac-deploy alone, and closed."
  }

  # The provider writes these right after the template makes the pair, so they must be the
  # template's own, or they would be cleared.
  assert {
    condition = (
      azuread_application.from_template[0].web[0].homepage_url == "https://account.activedirectory.windowsazure.com:444/applications/default.aspx?metadata=customappsso|ISV9.1|primary|z" &&
      length(azuread_application.from_template[0].web[0].redirect_uris) == 0 &&
      azuread_application.from_template[0].api[0].requested_access_token_version == 2
    )
    error_message = "An application from the Custom template must keep the template's home page and token version."
  }

  assert {
    condition = azuread_service_principal.this.tags == toset([
      "WindowsAzureActiveDirectoryCustomSingleSignOnApplication",
      "WindowsAzureActiveDirectoryIntegratedApp",
    ])
    error_message = "The enterprise application must keep the Custom template's tags."
  }
}

run "a_gallery_application_uses_its_own_template" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key          = "example"
      purpose      = "Example application"
      createdFrom  = "gallery"
      templateId   = "229946b9-a9fb-45b8-9531-efa47453ac9e"
      environments = { dev = {} }
    }
  }

  assert {
    condition     = azuread_application.from_template[0].template_id == "229946b9-a9fb-45b8-9531-efa47453ac9e"
    error_message = "A gallery application must be made from the template its file names."
  }

  assert {
    condition = (
      azuread_application.from_template[0].web[0].homepage_url == "https://samltoolkit.azurewebsites.net/SAML/Consume?metadata=samltoolkit|ISV9.2|primary|z" &&
      azuread_application.from_template[0].web[0].redirect_uris == toset(["https://samltoolkit.azurewebsites.net/SAML/Consume"]) &&
      azuread_application.from_template[0].api[0].requested_access_token_version == 2 &&
      azuread_service_principal.this.tags == toset(["WindowsAzureActiveDirectoryIntegratedApp"])
    )
    error_message = "An application from the SAML Toolkit's template must keep the template's settings and tags."
  }
}

run "each_tenant_gets_only_its_own_redirects" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    environment     = "test"
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key         = "example"
      purpose     = "Example application"
      createdFrom = "registration"
      environments = {
        dev  = { redirectUris = ["https://example.dev.invalid/signin"] }
        test = { redirectUris = ["https://example.test.invalid/signin"] }
        prod = {}
      }
    }
  }

  assert {
    condition     = azuread_application.this[0].web[0].redirect_uris == toset(["https://example.test.invalid/signin"])
    error_message = "An application must get the redirects of its own tenant, and no other."
  }
}

run "a_registered_application_gets_exactly_its_files_roles" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key          = "example"
      purpose      = "Example application"
      createdFrom  = "registration"
      signOn       = { mode = "oidc" }
      roles        = ["Agent", "Administrator"]
      environments = { dev = {} }
    }
  }

  assert {
    condition = toset([for r in azuread_application.this[0].app_role : r.value]) == toset(["Agent", "Administrator"]) && alltrue([
      for r in azuread_application.this[0].app_role : r.enabled && r.allowed_member_types == toset(["User"])
    ])
    error_message = "The application must offer exactly the roles its file lists, to people."
  }

  # The same key and role always give the same ID, so a role is never replaced by accident.
  assert {
    condition     = contains([for r in azuread_application.this[0].app_role : r.id], uuidv5("url", "https://idac.invalid/example/roles/Agent"))
    error_message = "A role's ID must come from its application's key and its name."
  }

  # Access packages name a role by this ID, which Python works out the same way
  # (entra_iac.packages.role_id, and its test).
  assert {
    condition     = contains([for r in azuread_application.this[0].app_role : r.id], "b29b979c-2ae5-5777-bcbc-c9ac2c5ea751")
    error_message = "A role's ID must be the one entra_iac.packages.role_id gives."
  }

  assert {
    condition     = azuread_service_principal.this.preferred_single_sign_on_mode == null && length(azuread_service_principal_token_signing_certificate.this) == 0
    error_message = "An OIDC application must not be set up for SAML."
  }
}

run "an_api_offers_its_application_roles_to_applications_and_takes_version_2_tokens" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key              = "example-tool"
      purpose          = "Example API"
      createdFrom      = "registration"
      applicationRoles = ["Tools.Use"]
      environments     = { dev = {} }
    }
  }

  assert {
    condition = toset([for r in azuread_application.this[0].app_role : r.value]) == toset(["Tools.Use"]) && alltrue([
      for r in azuread_application.this[0].app_role : r.enabled && r.allowed_member_types == toset(["Application"])
    ])
    error_message = "An API must offer exactly its application roles, to applications only."
  }

  assert {
    condition     = one(azuread_application.this[0].app_role).id == uuidv5("url", "https://idac.invalid/example-tool/roles/Tools.Use")
    error_message = "An application role's ID must come from its application's key and its name."
  }

  assert {
    condition     = one(azuread_application.this[0].api).requested_access_token_version == 2
    error_message = "An API that applications call must take version 2 tokens."
  }

  assert {
    condition     = azuread_service_principal.this.app_role_assignment_required
    error_message = "Only an identity given the role may get a token for the API."
  }
}

run "a_saml_application_gets_its_services_addresses_and_its_certificates" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key         = "example"
      purpose     = "Example application"
      createdFrom = "gallery"
      templateId  = "229946b9-a9fb-45b8-9531-efa47453ac9e"
      signOn      = { mode = "saml" }
      signingCertificates = [
        { name = "first", expires = "2027-06-30", active = true },
        { name = "second", expires = "2027-11-30", active = false },
      ]
      environments = {
        dev = {
          entityId     = "https://saml.example.com/dev"
          signOnUrl    = "https://saml.example.com/sign-in"
          redirectUris = ["https://saml.example.com/consume"]
        }
      }
    }
  }

  assert {
    condition = (
      azuread_application.from_template[0].identifier_uris == toset(["https://saml.example.com/dev"]) &&
      azuread_application.from_template[0].web[0].redirect_uris == toset(["https://saml.example.com/consume"])
    )
    error_message = "A SAML application must use the identifier and reply address its file names."
  }

  assert {
    condition = (
      azuread_service_principal.this.preferred_single_sign_on_mode == "saml" &&
      azuread_service_principal.this.login_url == "https://saml.example.com/sign-in"
    )
    error_message = "Its enterprise application must sign in with SAML, starting at the service."
  }

  assert {
    condition = {
      for name, c in azuread_service_principal_token_signing_certificate.this : name => [c.display_name, c.end_date]
      } == {
      first  = ["CN=example-first", "2027-06-30T00:00:00Z"]
      second = ["CN=example-second", "2027-11-30T00:00:00Z"]
    }
    error_message = "Each signing certificate must have its name and the end date its file gives."
  }
}

# Phase 9: a retiring application lets nobody sign in, unless it provisions accounts here.
run "a_retiring_application_lets_nobody_sign_in" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key          = "example"
      purpose      = "Example application"
      createdFrom  = "registration"
      lifecycle    = "retiring"
      environments = { dev = {} }
    }
  }

  assert {
    condition     = azuread_service_principal.this.account_enabled == false
    error_message = "A retiring application must let nobody sign in."
  }
}

run "a_retiring_application_that_provisions_here_keeps_running_until_its_accounts_are_disabled" {
  command = apply

  module {
    source = "../../modules/application"
  }

  variables {
    owner_object_id = "00000000-0000-0000-0000-0000000000dd"
    manifest = {
      key          = "example"
      purpose      = "Example application"
      createdFrom  = "registration"
      lifecycle    = "retiring"
      provisioning = { users = { userName = "[userPrincipalName]" } }
      environments = { dev = { provisioning = "https://scim.example.com/scim" } }
    }
  }

  assert {
    condition     = azuread_service_principal.this.account_enabled == true
    error_message = "Provisioning must keep running while the accounts are disabled."
  }
}
