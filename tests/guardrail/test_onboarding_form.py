"""The onboarding issue form asks for the application file's own fields, and no others."""

import json

import yaml


def test_the_form_asks_for_fields_of_the_application_file(root):
    form = yaml.safe_load(
        (root / ".github/ISSUE_TEMPLATE/onboard-application.yml").read_text(encoding="utf-8")
    )
    schema = json.loads((root / "schemas/application.schema.json").read_text(encoding="utf-8"))
    tenant = schema["properties"]["environments"]["properties"]["dev"]["properties"]
    asked = {item["id"] for item in form["body"] if "id" in item} - {"confirm"}
    assert asked <= set(schema["properties"]) | set(tenant)
    # The identity team writes the lifecycle, and each tenant's entry from the answers.
    assert set(schema["required"]) - {"lifecycle", "environments"} <= asked
