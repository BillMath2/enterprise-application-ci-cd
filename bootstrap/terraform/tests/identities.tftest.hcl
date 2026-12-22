# Runs against imitation providers, so it needs no sign-in and creates nothing.

mock_provider "azuread" {
  mock_data "azuread_service_principal" {
    defaults = {
      object_id = "00000000-0000-0000-0000-0000000000aa"
      app_role_ids = {
        "Application.Read.All"                     = "00000000-0000-0000-0000-000000000001"
        "Application.ReadWrite.OwnedBy"            = "00000000-0000-0000-0000-000000000002"
        "Application.ReadWrite.All"                = "00000000-0000-0000-0000-000000000003"
        "Directory.Read.All"                       = "00000000-0000-0000-0000-000000000004"
        "AppRoleAssignment.ReadWrite.All"          = "00000000-0000-0000-0000-000000000005"
        "DelegatedPermissionGrant.ReadWrite.All"   = "00000000-0000-0000-0000-000000000006"
        "Synchronization.Read.All"                 = "00000000-0000-0000-0000-000000000007"
        "Policy.Read.All"                          = "00000000-0000-0000-0000-000000000008"
        "Policy.ReadWrite.ConditionalAccess"       = "00000000-0000-0000-0000-000000000009"
        "EntitlementManagement.Read.All"           = "00000000-0000-0000-0000-00000000000a"
        "AgentIdentityBlueprint.Create"            = "00000000-0000-0000-0000-0000000000b1"
        "AgentIdentityBlueprint.Read.All"          = "00000000-0000-0000-0000-0000000000b2"
        "AgentIdentityBlueprintPrincipal.Create"   = "00000000-0000-0000-0000-0000000000b3"
        "AgentIdentityBlueprintPrincipal.Read.All" = "00000000-0000-0000-0000-0000000000b4"
        "AgentIdentity.Read.All"                   = "00000000-0000-0000-0000-0000000000b5"
        "AgentIdentity.ReadWrite.All"              = "00000000-0000-0000-0000-0000000000b6"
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
      read    = "repo:example@1/repository@2:environment:dev-read"
      deploy  = "repo:example@1/repository@2:environment:dev"
      consent = "repo:example@1/repository@2:environment:dev-consent"
      policy  = "repo:example@1/repository@2:environment:dev-policy"
    }
    error_message = "An identity trusts the wrong GitHub environment."
  }
}

run "permissions_are_exactly_what_phase_6_needs" {
  command = plan

  assert {
    condition = { for k, v in azuread_app_role_assignment.graph : k => v.app_role_id } == {
      "read/Application.Read.All"                      = "00000000-0000-0000-0000-000000000001"
      "read/Directory.Read.All"                        = "00000000-0000-0000-0000-000000000004"
      "read/Synchronization.Read.All"                  = "00000000-0000-0000-0000-000000000007"
      "read/Policy.Read.All"                           = "00000000-0000-0000-0000-000000000008"
      "deploy/Application.ReadWrite.OwnedBy"           = "00000000-0000-0000-0000-000000000002"
      "consent/AppRoleAssignment.ReadWrite.All"        = "00000000-0000-0000-0000-000000000005"
      "consent/DelegatedPermissionGrant.ReadWrite.All" = "00000000-0000-0000-0000-000000000006"
      "consent/Application.Read.All"                   = "00000000-0000-0000-0000-000000000001"
      "policy/Policy.Read.All"                         = "00000000-0000-0000-0000-000000000008"
      "policy/Policy.ReadWrite.ConditionalAccess"      = "00000000-0000-0000-0000-000000000009"
    }
    error_message = "An identity has a permission it should not have."
  }

  assert {
    condition = alltrue([
      for k, app in azuread_application.pipeline :
      length(one(app.required_resource_access).resource_access) == length([for r in keys(azuread_app_role_assignment.graph) : r if startswith(r, "${k}/")])
    ])
    error_message = "An identity asks for different permissions from the ones it is granted."
  }

  assert {
    condition     = alltrue([for app in azuread_application.pipeline : app.owners == null && length(app.password) == 0])
    error_message = "A pipeline identity must not have an owner or a password."
  }
}

run "a_catalog_lets_the_read_identity_read_access_packages" {
  command = plan

  variables {
    has_catalog = true
  }

  assert {
    condition = [for k in keys(azuread_app_role_assignment.graph) : k if startswith(k, "read/")] == [
      "read/Application.Read.All",
      "read/Directory.Read.All",
      "read/EntitlementManagement.Read.All",
      "read/Policy.Read.All",
      "read/Synchronization.Read.All",
    ]
    error_message = "With a catalog, the read identity should gain only EntitlementManagement.Read.All."
  }

  assert {
    condition     = length(azuread_app_role_assignment.graph) == 11 && length(one(azuread_application.pipeline["read"].required_resource_access).resource_access) == 5
    error_message = "A catalog should change only what the read identity holds and asks for."
  }
}

run "an_agent_adds_idac_agent_and_lets_the_read_identity_read_it" {
  command = plan

  variables {
    has_agent = true
  }

  assert {
    condition     = azuread_application_federated_identity_credential.github["agent"].subject == "repo:example@1/repository@2:environment:dev-agent"
    error_message = "idac-agent should trust only the dev-agent environment."
  }

  assert {
    condition = [for k in keys(azuread_app_role_assignment.graph) : k if startswith(k, "agent/")] == [
      "agent/AgentIdentity.ReadWrite.All",
      "agent/AgentIdentityBlueprint.Create",
      "agent/AgentIdentityBlueprint.Read.All",
      "agent/AgentIdentityBlueprintPrincipal.Create",
      "agent/AgentIdentityBlueprintPrincipal.Read.All",
    ]
    error_message = "idac-agent has a permission it should not have."
  }

  assert {
    condition = [for k in keys(azuread_app_role_assignment.graph) : k if startswith(k, "read/Agent")] == [
      "read/AgentIdentity.Read.All",
      "read/AgentIdentityBlueprint.Read.All",
      "read/AgentIdentityBlueprintPrincipal.Read.All",
    ]
    error_message = "With an agent, the read identity should gain only the Agent ID read permissions."
  }

  assert {
    condition = [for k in keys(azuread_app_role_assignment.graph) : k if startswith(k, "consent/Agent")] == [
      "consent/AgentIdentity.Read.All",
      "consent/AgentIdentityBlueprint.Read.All",
    ]
    error_message = "With an agent, the consent identity should gain only what finds the agent identity."
  }

  assert {
    condition     = [for k in keys(azurerm_role_assignment.storage) : k if startswith(k, "agent/")] == ["agent/evidence"]
    error_message = "idac-agent should only add evidence."
  }

  assert {
    condition     = length(azuread_app_role_assignment.graph) == 20 && azuread_application.pipeline["agent"].owners == null
    error_message = "An agent should add only idac-agent's five permissions, idac-read's three, and idac-consent's two, and no owner."
  }
}

run "without_an_agent_there_is_no_idac_agent" {
  command = plan

  assert {
    condition     = !contains(keys(azuread_application.pipeline), "agent") && length([for k in keys(azuread_app_role_assignment.graph) : k if strcontains(k, "Agent")]) == 0
    error_message = "A tenant without an agent should have no idac-agent and no Agent ID permission."
  }
}

run "read_identity_cannot_change_state" {
  command = plan

  assert {
    condition     = [for k in ["read/state-deploy", "read/state-policy"] : azurerm_role_assignment.storage[k].role_definition_name] == ["Storage Blob Data Reader", "Storage Blob Data Reader"]
    error_message = "The read identity can change state."
  }

  assert {
    condition     = azurerm_role_assignment.storage["policy/state-deploy"].role_definition_name == "Storage Blob Data Reader"
    error_message = "The policy identity can change deployment state."
  }

  assert {
    condition     = alltrue([for k, v in azurerm_role_assignment.storage : !endswith(k, "/state-bootstrap")])
    error_message = "Only an administrator may reach the bootstrap state."
  }

  assert {
    condition     = [for k, v in azurerm_role_assignment.storage : k if startswith(k, "consent/")] == ["consent/evidence"]
    error_message = "The consent identity needs only to add evidence."
  }
}

run "prod_uses_prod_environments" {
  command = plan

  variables {
    environment = "prod"
  }

  assert {
    condition     = alltrue([for c in azuread_application_federated_identity_credential.github : can(regex(":environment:prod(-read|-consent|-policy)?$", c.subject))])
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
