"""Each application's own checks, run as the pipeline runs them, with real scripts."""

import json

import pytest

from entra_iac import app_checks
from entra_iac.repository import Repository

TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
IDS = {"application": "a", "client": "c", "enterprise": "e"}


def app(*checks, lifecycle="active"):
    return {"lifecycle": lifecycle, "checks": list(checks)}


@pytest.fixture
def setup(tmp_path):
    """A repository with one application, whose check script a test writes."""
    folder = tmp_path / "checks" / "example"
    folder.mkdir(parents=True)

    def make(script, applications=None, env=None):
        (folder / "check.py").write_text(script, encoding="utf-8")
        repo = Repository(
            environments={"dev": {"tenantId": TENANT}},
            applications=applications or {"example": app("checks/example/check.py")},
        )
        values = {
            "APPLICATIONS": json.dumps({"example": IDS}),
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            **(env or {}),
        }
        return app_checks.run(tmp_path, repo, "dev", values)

    return make


def verified(tmp_path):
    file = tmp_path / "output"
    return file.exists() and "verified=true" in file.read_text()


def test_a_passing_check_lets_the_release_move_on(setup, tmp_path, capsys):
    assert setup("print('all good')") == 0
    assert verified(tmp_path)
    assert "PASS  example: checks/example/check.py: all good" in capsys.readouterr().out


def test_a_failing_check_stops_the_release(setup, tmp_path, capsys):
    assert setup("import sys\nprint('the app said no')\nsys.exit(3)") == 1
    assert not verified(tmp_path)
    assert "FAIL  example: checks/example/check.py: the app said no" in capsys.readouterr().out


def test_a_check_is_told_the_tenant_and_the_applications_ids(setup, capsys):
    script = (
        "import os\n"
        "names = ['IDAC_ENVIRONMENT', 'IDAC_TENANT_ID', 'IDAC_APPLICATION_ID', 'IDAC_CLIENT_ID',"
        " 'IDAC_ENTERPRISE_ID']\n"
        "print(' '.join(os.environ[n] for n in names))\n"
    )
    assert setup(script) == 0
    assert f"dev {TENANT} a c e" in capsys.readouterr().out


def test_a_check_gets_nothing_else_from_the_job(setup, monkeypatch, capsys):
    # GitHub puts what a job needs to ask for a sign-in token in variables like these.
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "would-be-a-secret")
    monkeypatch.setenv("AZURE_CLIENT_ID", "some-identity")
    script = (
        "import os\n"
        "leaked = [n for n in os.environ if n.startswith(('ACTIONS_', 'AZURE_', 'GITHUB_'))]\n"
        "print('leaked:', leaked)\n"
        "raise SystemExit(1 if leaked else 0)\n"
    )
    assert setup(script) == 0
    assert "leaked: []" in capsys.readouterr().out


def test_a_check_uses_the_standard_library_only(setup, capsys):
    assert setup("import jsonschema") == 1
    assert "ModuleNotFoundError" in capsys.readouterr().out


def test_a_check_that_runs_too_long_fails(setup, monkeypatch, capsys):
    monkeypatch.setattr(app_checks, "LIMIT", 1)
    run_check = app_checks.run_check
    monkeypatch.setattr(
        app_checks,
        "run_check",
        lambda root, script, variables: run_check(root, script, variables, 1),
    )
    assert setup("import time\ntime.sleep(30)") == 1
    assert "did not finish within 1 seconds" in capsys.readouterr().out


def test_only_one_short_line_of_output_reaches_the_public_log(setup, capsys):
    script = "print('private detail')\nprint('x' * 500 + '\\x1b[31m')\n"
    assert setup(script) == 0
    out = capsys.readouterr().out
    assert "private detail" not in out
    line = [x for x in out.splitlines() if x.startswith("PASS")][0]
    assert line.endswith("...") and len(line.split(": ", 2)[2]) == app_checks.LONGEST_LINE
    assert "\x1b" not in out


def test_an_application_verify_could_not_vouch_for_fails(setup, capsys):
    assert setup("print('fine')", env={"APPLICATIONS": "{}"}) == 1
    assert "verify did not pass on its IDs" in capsys.readouterr().out


def test_a_check_can_be_made_to_fail_on_purpose(setup, tmp_path, capsys):
    # Started by hand, to show that a failing check stops the release before the next tenant.
    assert setup("print('fine')", env={"FAIL_CHECKS": "true"}) == 1
    assert not verified(tmp_path)
    assert "FAIL  drill: this check fails on purpose" in capsys.readouterr().out


def test_an_application_that_is_not_active_is_not_checked(setup, tmp_path):
    retiring = {"example": app("checks/example/check.py", lifecycle="retiring")}
    assert setup("raise SystemExit(1)", applications=retiring) == 0
    assert verified(tmp_path)


def test_no_checks_at_all_still_passes(setup, tmp_path, capsys):
    assert setup("raise SystemExit(1)", applications={"example": app()}) == 0
    assert verified(tmp_path)
    assert "no application has checks of its own" in capsys.readouterr().out
