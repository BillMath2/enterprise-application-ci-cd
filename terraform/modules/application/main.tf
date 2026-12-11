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
}

resource "azuread_application" "this" {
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

output "client_id" {
  value = azuread_application.this.client_id
}

output "object_id" {
  value = azuread_application.this.object_id
}
