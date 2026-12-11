# The pipeline's own identities. An administrator runs this; the pipeline never does.

locals {
  graph_app_id = "00000003-0000-0000-c000-000000000000"

  # Add an identity or permission only when a phase needs it.
  identities = {
    read = {
      purpose            = "Plans, verification, and drift. Cannot change anything."
      github_environment = "${var.environment}-read"
      graph_permission   = "Application.Read.All"
      containers = {
        state-deploy = "Storage Blob Data Reader"
        evidence     = "Storage Blob Data Contributor"
      }
    }
    deploy = {
      purpose            = "Applications this identity owns."
      github_environment = var.environment
      graph_permission   = "Application.ReadWrite.OwnedBy"
      containers = {
        state-deploy = "Storage Blob Data Contributor"
        evidence     = "Storage Blob Data Contributor"
      }
    }
  }

  storage_roles = merge([
    for name, identity in local.identities : {
      for container, role in identity.containers :
      "${name}/${container}" => { identity = name, container = container, role = role }
    }
  ]...)
}

data "azuread_service_principal" "graph" {
  client_id = local.graph_app_id
}

# No owners are set, because an owner could add a credential and act as the pipeline.
resource "azuread_application" "pipeline" {
  for_each = local.identities

  display_name            = "idac-${each.key}"
  description             = each.value.purpose
  notes                   = "Created by bootstrap/terraform. Do not edit by hand."
  sign_in_audience        = "AzureADMyOrg"
  prevent_duplicate_names = true

  required_resource_access {
    resource_app_id = local.graph_app_id

    resource_access {
      id   = data.azuread_service_principal.graph.app_role_ids[each.value.graph_permission]
      type = "Role"
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "azuread_service_principal" "pipeline" {
  for_each = local.identities

  client_id   = azuread_application.pipeline[each.key].client_id
  description = each.value.purpose
  notes       = "Created by bootstrap/terraform. Do not edit by hand."

  lifecycle {
    prevent_destroy = true
  }
}

# Each identity trusts one GitHub environment, so no password or key exists.
resource "azuread_application_federated_identity_credential" "github" {
  for_each = local.identities

  application_id = azuread_application.pipeline[each.key].id
  display_name   = "github-${each.value.github_environment}"
  description    = "GitHub jobs that use the ${each.value.github_environment} environment"
  issuer         = "https://token.actions.githubusercontent.com"
  audiences      = ["api://AzureADTokenExchange"]
  subject        = "${var.github_subject_prefix}:environment:${each.value.github_environment}"
}

resource "azuread_app_role_assignment" "graph" {
  for_each = local.identities

  app_role_id         = data.azuread_service_principal.graph.app_role_ids[each.value.graph_permission]
  principal_object_id = azuread_service_principal.pipeline[each.key].object_id
  resource_object_id  = data.azuread_service_principal.graph.object_id
}

resource "azurerm_role_assignment" "storage" {
  for_each = local.storage_roles

  scope                = "${var.storage_account_id}/blobServices/default/containers/${each.value.container}"
  role_definition_name = each.value.role
  principal_id         = azuread_service_principal.pipeline[each.value.identity].object_id
  principal_type       = "ServicePrincipal"
}
