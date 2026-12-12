# Runs against an imitation provider, so it needs no sign-in and creates nothing.

mock_provider "azuread" {}

variables {
  environment      = "dev"
  tenant_id        = "00000000-0000-0000-0000-00000000000d"
  deploy_object_id = "00000000-0000-0000-0000-0000000000dd"

  # Sample files, not the real ones. The imitation provider cannot import, so a real manifest
  # that takes over a left-behind application would otherwise fail this test. The real
  # manifests are checked by the schema and guardrail tests, and by every release's plan.
  manifests = "tests/manifests"
}

run "every_active_manifest_becomes_one_application" {
  command = plan

  assert {
    condition     = keys(module.application) == ["sample-app"]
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
      environments = { dev = { redirectUris = ["https://example.com/signin"] } }
    }
  }

  assert {
    condition     = azuread_application.this.owners == toset(["00000000-0000-0000-0000-0000000000dd"])
    error_message = "Only idac-deploy may own a managed application."
  }

  assert {
    condition     = azuread_application.this.sign_in_audience == "AzureADMyOrg" && length(azuread_application.this.password) == 0
    error_message = "The application must be single-tenant and have no password."
  }

  assert {
    condition     = azuread_application.this.notes == "idac:example"
    error_message = "The key must be written to the application."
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
      key     = "example"
      purpose = "Example application"
      environments = {
        dev  = { redirectUris = ["https://example.dev.invalid/signin"] }
        test = { redirectUris = ["https://example.test.invalid/signin"] }
        prod = {}
      }
    }
  }

  assert {
    condition     = azuread_application.this.web[0].redirect_uris == toset(["https://example.test.invalid/signin"])
    error_message = "An application must get the redirects of its own tenant, and no other."
  }
}
