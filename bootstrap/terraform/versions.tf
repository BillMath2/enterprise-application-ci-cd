terraform {
  required_version = "~> 1.17"

  required_providers {
    azuread = {
      source  = "hashicorp/azuread"
      version = "3.10.0"
    }
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "5.16.0"
    }
  }

  # The account and container are supplied by "entra-iac bootstrap".
  backend "azurerm" {
    container_name   = "state-bootstrap"
    key              = "bootstrap.tfstate"
    use_azuread_auth = true
    use_cli          = true
  }
}

provider "azuread" {
  tenant_id = var.tenant_id
}

provider "azurerm" {
  tenant_id                       = var.tenant_id
  subscription_id                 = var.subscription_id
  resource_provider_registrations = "none"
  features {}
}
