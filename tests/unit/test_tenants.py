import io
import json
import urllib.error

import pytest

from entra_iac import cli, repository, tenants


def environments(root):
    return repository.load(root)[0]


def real_ids(repo):
    ids = {}
    for env in repo.environments.values():
        ids[env["customDomain"]] = env["tenantId"]
        if "initialDomain" in env:
            ids[env["initialDomain"]] = env["tenantId"]
    return ids


def test_matching_domains_pass(root):
    repo = environments(root)
    assert tenants.check_tenants(repo, real_ids(repo).get) == []


def test_wrong_tenant_is_caught(root):
    repo = environments(root)
    ids = real_ids(repo) | {"barndogcorp.com": repo.environments["dev"]["tenantId"]}
    assert [p.path for p in tenants.check_tenants(repo, ids.get)] == ["environments/prod.json"]


def test_unknown_domain_is_caught(root):
    repo = environments(root)
    problems = tenants.check_tenants(repo, lambda domain: None)
    assert len(problems) == 5
    assert "no tenant holds" in problems[0].message


def test_failed_lookup_is_never_a_pass(root):
    def broken(domain):
        raise tenants.LookupFailed("HTTP 503")

    problems = tenants.check_tenants(environments(root), broken)
    assert problems and all("could not check" in p.message for p in problems)


def test_command_fails_when_lookup_fails(root, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise OSError("no network")

    monkeypatch.setattr(tenants.urllib.request, "urlopen", broken)
    monkeypatch.setattr(tenants.time, "sleep", lambda seconds: None)
    assert cli.main(["--root", str(root), "check-tenants"]) == 1
    assert "could not check" in capsys.readouterr().out


def answer(monkeypatch, result):
    def fake(url, timeout):
        if isinstance(result, Exception):
            raise result
        return io.BytesIO(json.dumps(result).encode())

    monkeypatch.setattr(tenants.urllib.request, "urlopen", fake)
    monkeypatch.setattr(tenants.time, "sleep", lambda seconds: None)


def test_lookup_reads_the_issuer(monkeypatch):
    tenant = "00000000-0000-0000-0000-000000000001"
    answer(monkeypatch, {"issuer": f"https://login.microsoftonline.com/{tenant}/v2.0"})
    assert tenants.lookup("example.com") == tenant


def test_lookup_of_a_domain_nobody_holds(monkeypatch):
    answer(monkeypatch, urllib.error.HTTPError("", 400, "Bad Request", None, None))
    assert tenants.lookup("example.com") is None


@pytest.mark.parametrize(
    "result",
    [
        urllib.error.HTTPError("", 503, "Unavailable", None, None),
        OSError("no network"),
        {"issuer": "https://example.com/elsewhere"},
        {},
    ],
)
def test_lookup_without_an_answer_raises(monkeypatch, result):
    answer(monkeypatch, result)
    with pytest.raises(tenants.LookupFailed):
        tenants.lookup("example.com")
