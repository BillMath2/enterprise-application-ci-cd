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


# idac-deploy against things it must not change

SECRET = b'{"keyId": "k1", "secretText": "VERY-SECRET-VALUE"}'
POLICY_ERROR = (
    b'{"error": {"code": "CredentialTypeNotAllowedAsPerAppPolicy", '
    b'"message": "Credential type not allowed as per assigned policy."}}'
)
DENIED = b'{"error": {"code": "Authorization_RequestDenied"}}'


class Worker:
    manifest = {"clientIds": {"read": "r", "deploy": "d"}}

    def token(self, resource):
        return "token"


def entra(monkeypatch, answers):
    """Answer each Graph call from the first matching (method, text in URL) in answers."""
    calls = []

    def call(method, url, token="", data=None, **headers):
        calls.append((method, url, data))
        for (wanted, part), answer in answers.items():
            if method == wanted and part in url:
                return answer
        return 404, b"{}"

    monkeypatch.setattr(drills.signin, "call", call)
    monkeypatch.setattr(drills, "job", lambda root, identity, env: Worker())
    return calls


REFUSED = {
    ("PATCH", "appId='r'"): (403, DENIED),
    ("POST", "appId='r')/addPassword"): (403, DENIED),
    ("POST", "appId='d')/addPassword"): (403, DENIED),
    ("POST", "federatedIdentityCredentials"): (403, DENIED),
    ("POST", "applications/orphan/addPassword"): (400, POLICY_ERROR),
    ("GET", "applications/orphan?"): (200, b'{"passwordCredentials": []}'),
}


def test_every_refusal_passes(monkeypatch, tmp_path, capsys):
    entra(monkeypatch, REFUSED)
    assert drills.credential_drills(tmp_path, {}, "orphan") == [True] * 5
    assert "CredentialTypeNotAllowedAsPerAppPolicy" in capsys.readouterr().out


REMOVED = (204, b"")


def test_a_secret_that_was_allowed_is_removed_and_never_shown(monkeypatch, tmp_path, capsys):
    answers = {
        **REFUSED,
        ("POST", "applications/orphan/addPassword"): (200, SECRET),
        ("POST", "applications/orphan/removePassword"): REMOVED,
    }
    calls = entra(monkeypatch, answers)
    assert drills.credential_drills(tmp_path, {}, "orphan")[-1] is False
    removal = ("POST", f"{drills.GRAPH}/applications/orphan/removePassword", b'{"keyId": "k1"}')
    assert removal in calls
    out = capsys.readouterr().out
    assert "nothing was left behind" in out
    assert "VERY-SECRET-VALUE" not in out


def test_a_write_to_an_identity_that_was_allowed_is_undone(monkeypatch, tmp_path, capsys):
    answers = {
        **REFUSED,
        ("POST", "appId='r')/addPassword"): (200, SECRET),
        ("POST", "appId='r')/removePassword"): REMOVED,
    }
    calls = entra(monkeypatch, answers)
    assert drills.credential_drills(tmp_path, {}, "orphan")[1] is False
    assert any(url.endswith("appId='r')/removePassword") for _, url, _ in calls)
    out = capsys.readouterr().out
    assert "add a secret to idac-read: it was allowed, and nothing was left behind" in out
    assert "VERY-SECRET-VALUE" not in out


@pytest.mark.parametrize(
    ("allowed", "removal", "shown"),
    [
        (
            ("POST", "appId='r')/addPassword"),
            ("POST", "appId='r')/removePassword"),
            'must delete the client secret "drill, never used" from idac-read',
        ),
        (
            ("POST", "appId='d')/addPassword"),
            ("POST", "appId='d')/removePassword"),
            'must delete the client secret "drill, never used" from idac-deploy',
        ),
        (
            ("POST", "federatedIdentityCredentials"),
            ("DELETE", "federatedIdentityCredentials/t1"),
            'must delete the federated credential "drill-never-used" from idac-read',
        ),
    ],
)
@pytest.mark.parametrize("failure", [(403, b"{}"), (429, b"{}"), (500, b"{}")])
def test_an_undo_that_fails_says_what_is_left(
    monkeypatch, tmp_path, capsys, allowed, removal, shown, failure
):
    made = b'{"keyId": "k1", "id": "t1", "secretText": "VERY-SECRET-VALUE"}'
    entra(monkeypatch, {**REFUSED, allowed: (200, made), removal: failure})
    assert False in drills.credential_drills(tmp_path, {}, "orphan")
    out = capsys.readouterr().out
    assert "could not be undone" in out and shown in out
    assert "nothing was left behind" not in out
    assert "VERY-SECRET-VALUE" not in out


def test_an_answer_without_an_id_cannot_be_undone(monkeypatch, tmp_path, capsys):
    entra(monkeypatch, {**REFUSED, ("POST", "appId='r')/addPassword"): (200, b"{}")})
    assert drills.credential_drills(tmp_path, {}, "orphan")[1] is False
    assert "could not be undone" in capsys.readouterr().out


@pytest.mark.parametrize(
    "answer",
    [
        (400, b'{"error": {"code": "BadRequest", "message": "Invalid date"}}'),
        (403, DENIED),
        (500, b"{}"),
    ],
)
def test_a_secret_refused_for_another_reason_fails(monkeypatch, tmp_path, answer):
    entra(monkeypatch, {**REFUSED, ("POST", "applications/orphan/addPassword"): answer})
    assert drills.credential_drills(tmp_path, {}, "orphan")[-1] is False


def test_a_refusal_must_leave_no_secret_behind(monkeypatch, tmp_path):
    left = {("GET", "applications/orphan?"): (200, b'{"passwordCredentials": [{"keyId": "k"}]}')}
    entra(monkeypatch, {**REFUSED, **left})
    assert drills.credential_drills(tmp_path, {}, "orphan")[-1] is False
