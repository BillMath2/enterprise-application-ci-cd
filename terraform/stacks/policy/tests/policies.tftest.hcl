# Runs against an imitation provider, so it needs no sign-in and creates nothing.

mock_provider "azuread" {}

variables {
  environment = "dev"
  tenant_id   = "00000000-0000-0000-0000-00000000000d"
  groups = {
    emergency = "00000000-0000-0000-0000-0000000000e1"
    pilot     = "00000000-0000-0000-0000-0000000000f1"
  }
  applications = {
    sample-app = "00000000-0000-0000-0000-0000000000c1"
  }

  # Sample files, not the real ones. The real files are checked by the schema and guardrail
  # tests, and by every release's plan.
  policies = "tests/policies"
}

run "a_tenant_has_only_the_policies_that_give_it_a_state" {
  command = plan

  assert {
    condition     = keys(module.policy) == ["everyone", "one-app"]
    error_message = "Dev must have exactly the sample policies that give Dev a state."
  }
}

run "a_policy_for_everyone" {
  command = plan

  module {
    source = "../../modules/conditional-access"
  }

  variables {
    manifest = {
      key          = "everyone"
      users        = { all = true, excludeGroups = ["emergency"] }
      applications = ["all"]
      grant        = "mfa"
      environments = { dev = "report-only" }
    }
  }

  assert {
    condition     = azuread_conditional_access_policy.this.display_name == "idac:everyone"
    error_message = "The policy must be named after its key."
  }

  assert {
    condition     = azuread_conditional_access_policy.this.state == "enabledForReportingButNotEnforced"
    error_message = "report-only must make a report-only policy."
  }

  assert {
    condition = (
      azuread_conditional_access_policy.this.conditions[0].users[0].included_users == tolist(["All"]) &&
      azuread_conditional_access_policy.this.conditions[0].users[0].excluded_groups == tolist(["00000000-0000-0000-0000-0000000000e1"])
    )
    error_message = "It must cover everyone except the emergency group."
  }

  assert {
    condition = (
      azuread_conditional_access_policy.this.conditions[0].applications[0].included_applications == tolist(["All"]) &&
      azuread_conditional_access_policy.this.conditions[0].client_app_types == tolist(["all"])
    )
    error_message = "It must cover every application and every kind of client."
  }

  assert {
    condition = (
      azuread_conditional_access_policy.this.grant_controls[0].authentication_strength_policy_id == "/policies/authenticationStrengthPolicies/00000000-0000-0000-0000-000000000002" &&
      azuread_conditional_access_policy.this.grant_controls[0].built_in_controls == null
    )
    error_message = "mfa must require Microsoft's built-in multifactor authentication strength."
  }
}

run "a_policy_for_administrators" {
  command = plan

  module {
    source = "../../modules/conditional-access"
  }

  variables {
    manifest = {
      key          = "admins"
      users        = { roles = ["Global Administrator", "User Administrator"], excludeGroups = ["emergency"] }
      applications = ["all"]
      grant        = "phishing-resistant"
      environments = { dev = "on" }
    }
  }

  assert {
    condition = (
      azuread_conditional_access_policy.this.conditions[0].users[0].included_roles == tolist([
        "62e90394-69f5-4237-9190-012177145e10",
        "fe930be7-5e62-47db-91af-98c3a49a38b1",
      ]) &&
      azuread_conditional_access_policy.this.conditions[0].users[0].included_users == null
    )
    error_message = "Roles must be named by their template IDs, and cover no one else."
  }

  assert {
    condition     = azuread_conditional_access_policy.this.grant_controls[0].authentication_strength_policy_id == "/policies/authenticationStrengthPolicies/00000000-0000-0000-0000-000000000004"
    error_message = "phishing-resistant must require Microsoft's built-in phishing-resistant strength."
  }

  assert {
    condition     = azuread_conditional_access_policy.this.state == "enabled"
    error_message = "on must make an enforced policy."
  }
}

run "a_policy_that_blocks_older_sign_in_methods" {
  command = plan

  module {
    source = "../../modules/conditional-access"
  }

  variables {
    manifest = {
      key            = "legacy"
      users          = { all = true, excludeGroups = ["emergency"] }
      applications   = ["all"]
      clientAppTypes = ["exchangeActiveSync", "other"]
      grant          = "block"
      environments   = { dev = "off" }
    }
  }

  assert {
    condition     = azuread_conditional_access_policy.this.conditions[0].client_app_types == tolist(["exchangeActiveSync", "other"])
    error_message = "It must cover only the older kinds of client."
  }

  assert {
    condition = (
      azuread_conditional_access_policy.this.grant_controls[0].built_in_controls == tolist(["block"]) &&
      azuread_conditional_access_policy.this.grant_controls[0].authentication_strength_policy_id == null
    )
    error_message = "block must block, and ask for nothing else."
  }

  assert {
    condition     = azuread_conditional_access_policy.this.state == "disabled"
    error_message = "off must make a policy that is off."
  }
}

run "a_policy_that_blocks_device_code_sign_in" {
  command = plan

  module {
    source = "../../modules/conditional-access"
  }

  variables {
    manifest = {
      key                 = "device-code"
      users               = { all = true, excludeGroups = ["emergency"] }
      applications        = ["all"]
      authenticationFlows = ["deviceCodeFlow"]
      grant               = "block"
      environments        = { dev = "report-only" }
    }
  }

  assert {
    condition     = azuread_conditional_access_policy.this.conditions[0].authentication_flow_transfer_methods == toset(["deviceCodeFlow"])
    error_message = "It must cover device code sign-in."
  }
}

run "a_policy_for_a_pilot_group_and_one_application" {
  command = plan

  module {
    source = "../../modules/conditional-access"
  }

  variables {
    manifest = {
      key          = "one-app"
      users        = { groups = ["pilot"], excludeGroups = ["emergency"] }
      applications = ["sample-app"]
      grant        = "mfa"
      environments = { dev = "report-only" }
    }
  }

  assert {
    condition = (
      azuread_conditional_access_policy.this.conditions[0].users[0].included_groups == tolist(["00000000-0000-0000-0000-0000000000f1"]) &&
      azuread_conditional_access_policy.this.conditions[0].applications[0].included_applications == tolist(["00000000-0000-0000-0000-0000000000c1"])
    )
    error_message = "Groups and applications must be named by their IDs in this tenant."
  }
}

run "a_policy_without_the_emergency_exclusion_is_refused" {
  command = plan

  module {
    source = "../../modules/conditional-access"
  }

  variables {
    manifest = {
      key          = "careless"
      users        = { all = true, excludeGroups = ["pilot"] }
      applications = ["all"]
      grant        = "block"
      environments = { dev = "report-only" }
    }
  }

  expect_failures = [azuread_conditional_access_policy.this]
}
