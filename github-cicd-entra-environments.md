**ARCHITECTURE REFERENCE** 

# **GitHub CI/CD Architecture for Microsoft Entra Identity Automation** 

Use **one GitHub repository and three separate deployment environments**, each connected to one of your existing Microsoft Entra tenants. Promotion is mandatory through **Dev -> Test -> Prod**; Test is not optional. 

This Markdown reference reflects the three-tenant decision. The accompanying `github-cicd-entra-environments.pdf` is a historical reference and has not been updated. 

GitHub environments and Microsoft Entra tenants serve two different purposes. 

## **1. Recommended architecture** 

The three tenants already exist, and their directory (tenant) IDs are listed below. The domains identify the environments but do not replace the GUIDs in `AZURE_TENANT_ID`. 

|**Environment**|**Tenant domain**|**Directory (tenant) ID**|
|---|---|---|
|Dev|`dev.barndogcorp.com`|`bae113fe-c5a7-4575-8bc6-83b53fc19e4d`|
|Test|`test.barndogcorp.com`|`221d9498-364a-45f5-9eca-8bb5c5f517c1`|
|Prod|`barndogcorp.com`|`93981eba-ea10-4b66-a2c6-1fb824b6645f`|

Each environment has its own: 

- Entra tenant ID 

- Application registration and service principal 

- Federated identity credential 

- Microsoft Graph permissions 

- Configuration variables 

- Deployment approval requirements 

The underlying automation code remains the same. 

## **2. GitHub repository structure** 

I would structure the identity automation repository as follows: 

- `entra-identity-automation/ ├── .github/ │   └── workflows/ │       ├── ci.yml │       └── deploy.yml ├── environments/ │   ├── dev.json │   ├── test.json │   └── prod.json ├── applications/ │   ├── service-desk.json │   └── ai-agent.json ├── policies/ │   ├── conditional-access/ │   └── identity-governance/ ├── scripts/ │   ├── onboard-app.py │   ├── validate-app.py │   └── remove-app.py ├── tests/ ├── requirements.txt └── README.md` 

The scripts are shared across all three environments. The configuration files define environment-specific differences. 

This prevents the development, test, and production versions of your automation code from drifting apart. 

GitHub CI/CD | Microsoft Entra identity automation 

1 / 4 

## **3. GitHub branching strategy** 

You don't necessarily need a separate branch for each environment either. 

I would use a trunk-based development model. 

|**Event**|**Action**|
|---|---|
|Feature branch commit|Run unit tests|
|Pull request|Run CI and security scans|
|Merge into main|Deploy to Dev|
|Dev validation passes|Deploy to Test|
|Test validation passes|Request production approval|
|Approval granted|Deploy to Prod|



The important thing is that you promote the **same validated version of the code** through each environment. 

## **4. Tenant isolation options: background comparison** 

The comparison below explains the alternatives. This project has selected the **three-tenant** approach shown in section 1; it does not share Dev and Test or defer Test. 

|**Capability**|**One tenant**|**Two tenants**|**Three tenants**|
|---|---|---|---|
|Application onboarding|Yes|Yes|Yes|
|SAML/SSO testing|Yes|Yes|Yes|
|SCIM provisioning|Yes|Yes|Yes|
|Isolated Conditional Access|Limited|Yes|Yes|
|Tenant-wide settings testing|Limited|Yes|Yes|
|Production isolation|No|Yes|Yes|
|Independent Dev and Test|No|No|Yes|
|Cost|Lowest|Moderate|Highest|



Unlike deploying a conventional application, identity automation can modify tenant-wide security settings. Administrative units, groups, and application naming conventions do not provide complete tenant isolation. 

For example, you wouldn't want a development pipeline accidentally modifying a production Conditional Access policy or granting excessive Microsoft Graph permissions. 

GitHub CI/CD | Microsoft Entra identity automation 

2 / 4 

## **5. Create three GitHub environments** 

Under **Settings → Environments** , create: 

|**Variable**|**Dev**|**Test**|**Prod**|
|---|---|---|---|
|Tenant domain (reference)|`dev.barndogcorp.com`|`test.barndogcorp.com`|`barndogcorp.com`|
|`AZURE_TENANT_ID`|`bae113fe-c5a7-4575-8bc6-83b53fc19e4d`|`221d9498-364a-45f5-9eca-8bb5c5f517c1`|`93981eba-ea10-4b66-a2c6-1fb824b6645f`|
|`AZURE_CLIENT_ID`|`<DEV_DEPLOY_CLIENT_GUID>`|`<TEST_DEPLOY_CLIENT_GUID>`|`<PROD_DEPLOY_CLIENT_GUID>`|
|`ENVIRONMENT`|dev|test|prod|
|Required approval|No|Optional|Yes|



The variable names remain identical. GitHub supplies the appropriate values based on the environment specified in the deployment job. 

## **6. Create the deployment pipeline** 

The workflow must promote the same commit through Dev, Test and Prod in that order. Each environment must pass deployment validation before the next begins. A failed or skipped Test stage blocks production. The following outline shows the required dependency chain: 

```
name: Deploy Entra Configuration
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: echo "Run CI validation"
  deploy-dev:
    needs: validate
    uses: ./.github/workflows/deploy-entra.yml
    permissions:
      contents: read
      id-token: write
    with:
      environment: dev
  deploy-test:
    needs: deploy-dev
    uses: ./.github/workflows/deploy-entra.yml
    permissions:
      contents: read
      id-token: write
    with:
      environment: test
  deploy-prod:
    needs: deploy-test
    uses: ./.github/workflows/deploy-entra.yml
    permissions:
      contents: read
      id-token: write
    with:
      environment: prod
```

Notice that all three deployment jobs call the same reusable workflow, `deploy-entra.yml` . 

You would still need to implement that reusable workflow, actual validation tests, and the Microsoft Graph deployment scripts. Production approval would be configured through GitHub environment protection rules. 

GitHub CI/CD | Microsoft Entra identity automation 

3 / 4 

## **7. What I would build for your portfolio** 

Given your focus on identity architecture, security, governance, and AI, I would build a complete **Microsoft Entra Identity as Code platform** . 

Start with the following capabilities: 

|**Phase**|**Capability**|
|---|---|
|1|Automated application registration|
|2|Enterprise application creation|
|3|Microsoft Graph permission configuration|
|4|SAML and OIDC configuration|
|5|SCIM provisioning configuration|
|6|Conditional Access policies|
|7|Identity governance and access packages|
|8|Configuration drift detection|
|9|Application decommissioning|
|10|AI agent identity and access governance|



## **8. Licensing and cost considerations** 

You don't need to purchase three Azure subscriptions simply to manage three Entra tenants through Microsoft Graph. 

However, certain capabilities require appropriate Entra licensing, including: 

|**Feature**|**Typical licensing**|
|---|---|
|Basic application registrations|Entra ID Free|
|Service principals|Entra ID Free|
|Workload identity federation|Entra ID Free|
|Conditional Access|Entra ID P1|
|Identity Protection|Entra ID P2|
|Advanced identity governance|Entra ID Governance or applicable licenses|



Use the existing **Dev (`dev.barndogcorp.com`), Test (`test.barndogcorp.com`) and Prod (`barndogcorp.com`) tenants** from the beginning. No additional tenant creation is required. 

Plan licensing for the users and features exercised in each of the three tenants. Keep Dev and Test independently configured so the mandatory Test stage validates promotion before production approval. 

GitHub CI/CD | Microsoft Entra identity automation 

4 / 4
