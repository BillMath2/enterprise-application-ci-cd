import pytest

from entra_iac import drills
from entra_iac.pipeline import PipelineError


def test_a_refusal_for_the_right_reason_passes(capsys):
    def attempt():
        raise PipelineError("the plan changed after it was made")

    assert drills.expect_refusal("label", attempt, "changed after")
    assert "PASS  label" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("attempt", "shown"),
    [
        (lambda: None, "it was allowed"),
        (
            lambda: (_ for _ in ()).throw(PipelineError("something else")),
            "refused for another reason",
        ),
    ],
)
def test_anything_else_fails(capsys, attempt, shown):
    assert not drills.expect_refusal("label", attempt, "changed after")
    assert f"FAIL  label: {shown}" in capsys.readouterr().out


def test_removing_a_file_is_put_back_even_when_the_drill_fails(root, tmp_path, monkeypatch):
    import shutil

    for folder in ("environments", "applications", "policies", "schemas"):
        shutil.copytree(root / folder, tmp_path / folder)
    target = tmp_path / "applications" / "service-desk.json"
    before = target.read_bytes()

    def broken(*args, **kwargs):
        raise RuntimeError("no network")

    monkeypatch.setattr(drills.signin, "github_token", lambda env: "token")
    monkeypatch.setattr(drills, "job", broken)
    with pytest.raises(KeyError):  # The next drill needs a real GitHub environment.
        drills.read_drills(tmp_path, {})
    assert target.read_bytes() == before
