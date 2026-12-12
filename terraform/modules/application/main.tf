terraform {
  required_providers {
    azuread = {
      source = "hashicorp/azuread"
    }
  }
}

variable "manifest" {
  description = "One file from applications/"
  type        = any
}

variable "environment" {
  type = string
}

variable "owner_object_id" {
  description = "idac-deploy. Never a person, because an owner can add credentials."
  type        = string
}

locals {
  redirect_uris = try(var.manifest.environments[var.environment].redirectUris, [])

  # Microsoft's template for any application that is not in the gallery.
  non_gallery = "8adf8e6e-67b2-4cf2-a259-e3dc5476c621"
  template_id = (
    var.manifest.createdFrom == "gallery" ? try(var.manifest.templateId, null) :
    var.manifest.createdFrom == "nonGallery" ? local.non_gallery : null
  )

  # A template makes the enterprise application together with the application, and an
  # application being taken over may already have one. Either way it is taken over, not made.
  enterprise_exists = local.template_id != null || can(var.manifest.environments[var.environment].adoptObjectId)

  # Exactly one of the two application resources below exists.
  client_id = one(concat(azuread_application.this[*].client_id, azuread_application.from_template[*].client_id))
  object_id = one(concat(azuread_application.this[*].object_id, azuread_application.from_template[*].object_id))
}

# A registered application. Before Phase 2 this was the only kind, without a count.
resource "azuread_application" "this" {
  count = local.template_id == null ? 1 : 0

  display_name     = var.manifest.key
  description      = var.manifest.purpose
  sign_in_audience = "AzureADMyOrg"
  owners           = [var.owner_object_id]

  # The key finds this application again if a run is interrupted before its ID is saved.
  notes                   = "idac:${var.manifest.key}"
  prevent_duplicate_names = true

  dynamic "web" {
    for_each = length(local.redirect_uris) > 0 ? [local.redirect_uris] : []
    content {
      redirect_uris = web.value
    }
  }
}

moved {
  from = azuread_application.this
  to   = azuread_application.this[0]
}

# An application made from one of Microsoft's templates, which also makes its enterprise
# application. The template sets its own roles, scope, and sign-in addresses. Terraform leaves
# them as they are, rather than remove them on the next release; later phases manage them with
# resources of their own.
resource "azuread_application" "from_template" {
  count = local.template_id == null ? 0 : 1

  display_name     = var.manifest.key
  description      = var.manifest.purpose
  sign_in_audience = "AzureADMyOrg"
  owners           = [var.owner_object_id]
  template_id      = local.template_id

  notes                   = "idac:${var.manifest.key}"
  prevent_duplicate_names = true

  lifecycle {
    ignore_changes = [app_role, api, web]
  }
}

# The application's presence in this tenant. Nobody can use it until someone is given access.
resource "azuread_service_principal" "this" {
  client_id                    = local.client_id
  owners                       = [var.owner_object_id]
  app_role_assignment_required = true
  notes                        = "idac:${var.manifest.key}"
  use_existing                 = local.enterprise_exists

  # List it under Enterprise applications in the admin center. A template sets its own tags.
  dynamic "feature_tags" {
    for_each = local.template_id == null ? [true] : []
    content {
      enterprise = true
    }
  }
}

output "client_id" {
  value = local.client_id
}

output "object_id" {
  value = local.object_id
}

output "service_principal_object_id" {
  value = azuread_service_principal.this.object_id
}
