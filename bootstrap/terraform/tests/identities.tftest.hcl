# Runs against imitation providers, so it needs no sign-in and creates nothing.

mock_provider "azuread" {
  mock_data "azuread_service_principal" {
    defaults = {
      object_id = "00000000-0000-0000-0000-0000000000aa"
      app_role_ids = {
        "Application.Read.All"          = "00000000-0000-0000-0000-000000000001"
        "Application.ReadWrite.OwnedBy" = "00000000-0000-0000-0000-000000000002"
        "Application.ReadWrite.All"     = "00000000-0000-0000-0000-000000000003"
      }
    }
  }
}

mock_provider "azurerm" {}

variables {
  environment           = "dev"
  tenant_id             = "00000000-0000-0000-0000-00000000000d"
  subscription_id       = "00000000-0000-0000-0000-00000000000e"
  storage_account_id    = "/subscriptions/x/resourceGroups/x/providers/Microsoft.Storage/storageAccounts/x"
  github_subject_prefix = "repo:example@1/repository@2"
}

run "each_identity_trusts_only_its_own_github_environment" {
  command = plan

  assert {
    condition = { for k, v in azuread_application_federated_identity_credential.github : k => v.subject } == {
      read   = "repo:example@1/repository@2:environment:dev-read"
      deploy = "repo:example@1/repository@2:environment:dev"
    }
    error_message = "An identity trusts the wrong GitHub environment."
  }
}

run "permissions_are_exactly_what_phase_0_needs" {
  command = plan

  assert {
    condition = { for k, v in azuread_app_role_assignment.graph : k => v.app_role_id } == {
      read   = "00000000-0000-0000-0000-000000000001"
      deploy = "00000000-0000-0000-0000-000000000002"
    }
    error_message = "An identity has a permission it should not have."
  }

  assert {
    condition     = alltrue([for app in azuread_application.pipeline : app.owners == null && length(app.password) == 0])
    error_message = "A pipeline identity must not have an owner or a password."
  }
}

run "read_identity_cannot_change_state" {
  command = plan

  assert {
    condition     = azurerm_role_assignment.storage["read/state-deploy"].role_definition_name == "Storage Blob Data Reader"
    error_message = "The read identity can change state."
  }

  assert {
    condition     = alltrue([for k, v in azurerm_role_assignment.storage : !endswith(k, "/state-bootstrap")])
    error_message = "Only an administrator may reach the bootstrap state."
  }
}

run "prod_uses_prod_environments" {
  command = plan

  variables {
    environment = "prod"
  }

  assert {
    condition     = alltrue([for c in azuread_application_federated_identity_credential.github : can(regex(":environment:prod(-read)?$", c.subject))])
    error_message = "A Prod identity trusts another environment."
  }
}

run "repository_names_alone_are_not_trusted" {
  command = plan

  variables {
    github_subject_prefix = "repo:example/repository"
  }

  expect_failures = [var.github_subject_prefix]
}
