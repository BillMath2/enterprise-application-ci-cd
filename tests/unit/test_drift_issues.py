import json

from entra_iac import drift_issues

RUN = "https://github.com/o/r/actions/runs/9"


class FakeGitHub:
    """Holds issues the way GitHub would, and records every request."""

    def __init__(self, *issues, label=True):
        self.issues = {}
        for issue in issues:
            self.add(issue)
        self.label, self.sent = label, []

    def add(self, issue):
        number = len(self.issues) + 1
        self.issues[number] = {"number": number, "state": "open", **issue}
        return self.issues[number]

    def __call__(self, method, path, body=None):
        self.sent.append((method, path, body))
        if path == "labels/drift":
            return (200, {}) if self.label else (404, None)
        if (method, path) == ("POST", "labels"):
            self.label = True
            return 201, body
        if method == "GET" and path.startswith("issues?labels=drift&state=open"):
            return 200, [i for i in self.issues.values() if i["state"] == "open"]
        if (method, path) == ("POST", "issues"):
            return 201, self.add(body)
        if method == "POST" and path.endswith("/comments"):
            return 201, {}
        if method == "PATCH":
            self.issues[int(path.split("/")[1])].update(body)
            return 200, {}
        raise AssertionError(f"unexpected request: {method} {path}")

    def open(self):
        return sorted(
            i["body"].rsplit("\n", 1)[-1] for i in self.issues.values() if i["state"] == "open"
        )


def issue(environment, ref, part):
    return {"title": "old", "body": f"...\n<!-- drift:{environment}:{ref}:{part} -->"}


def finding(ref, part="terraform", **more):
    return {
        "id": ref,
        "environment": "dev",
        "part": part,
        "subject": "service-desk",
        "summary": 'update module.application["service-desk"].azuread_application.this (web)',
        "severity": "critical",
        "owner": "identity-team",
        "changedBy": "test1: Update application, on 2026-12-21",
        **more,
    }


def scanned(github, monkeypatch, capsys, **outputs):
    """Run the issue job after a scan of Dev whose outputs are these."""
    monkeypatch.setattr(drift_issues, "github", lambda env: github)
    env = {"RUN_URL": RUN, "EVIDENCE": "drift/dev/20261222T060000Z-9-1.json"}
    env |= {key.upper(): v if isinstance(v, str) else json.dumps(v) for key, v in outputs.items()}
    code = drift_issues.run("dev", env)
    return code, capsys.readouterr().out


def test_each_finding_has_one_issue_which_closes_only_when_a_full_read_no_longer_finds_it(
    monkeypatch, capsys
):
    github = FakeGitHub(
        issue("dev", "a" * 12, "terraform"),  # Still found.
        issue("dev", "b" * 12, "grants"),  # Gone, and its part was read in full.
        issue("dev", "c" * 12, "packages"),  # Not found, but its part could not be read.
        issue("dev", "d" * 12, "access"),  # Accepted for a while.
        issue("test", "e" * 12, "terraform"),  # Another tenant's.
        {
            "title": "a pull request",
            "body": issue("dev", "f" * 12, "x")["body"],
            "pull_request": {},
        },
    )
    code, out = scanned(
        github,
        monkeypatch,
        capsys,
        result="incomplete",
        scanned=["terraform", "grants", "access"],
        incomplete={"packages": "could not read the catalog's packages (HTTP 403)"},
        findings=[finding("a" * 12), finding("1" * 12, summary="has `backticks`")],
        excepted=[finding("d" * 12, "access", until="2027-01-31")],
    )
    # An incomplete scan fails its job, so that GitHub reports it.
    assert code == 1
    assert github.open() == sorted(
        [
            f"<!-- drift:dev:{'a' * 12}:terraform -->",
            f"<!-- drift:dev:{'1' * 12}:terraform -->",
            f"<!-- drift:dev:{'c' * 12}:packages -->",
            f"<!-- drift:test:{'e' * 12}:terraform -->",
            f"<!-- drift:dev:{'f' * 12}:x -->",
            "<!-- drift:dev:incomplete: -->",
        ]
    )
    new = github.issues[7]
    assert new["title"].startswith("Drift in dev: critical: has")
    assert new["labels"] == ["drift"]
    assert "**Who made the change:** test1: Update application, on 2026-12-21" in new["body"]
    assert "drift/dev/20261222T060000Z-9-1.json" in new["body"]
    assert "`has 'backticks'`" in new["body"]
    comments = [b["body"] for m, p, b in github.sent if p.endswith("/comments")]
    assert comments == [
        f"[This scan]({RUN}) no longer finds it.",
        "Excepted until 2027-01-31 in `policies/drift.json`.",
    ]
    incomplete = github.issues[8]["body"]
    assert "`packages`: could not read the catalog's packages (HTTP 403)" in incomplete
    assert "STOPPED  the scan of dev is incomplete" in out

    # The next scan reads everything and finds nothing, so every one of Dev's issues closes.
    code, _ = scanned(
        github, monkeypatch, capsys, result="clean", scanned=["terraform", "grants", "packages"]
    )
    assert code == 0
    assert github.open() == sorted(
        [f"<!-- drift:test:{'e' * 12}:terraform -->", f"<!-- drift:dev:{'f' * 12}:x -->"]
    )


def test_a_scan_that_stopped_or_came_late_is_reported(monkeypatch, capsys):
    github = FakeGitHub(issue("dev", "b" * 12, "grants"), label=False)
    code, _ = scanned(github, monkeypatch, capsys, missed="2026-12-21T03:00:00+00:00")
    assert code == 1
    # Nothing was read, so nothing closes. The label is made first.
    assert github.sent[:2] == [
        ("GET", "labels/drift", None),
        ("POST", "labels", drift_issues.LABEL),
    ]
    assert github.open() == sorted(
        [
            f"<!-- drift:dev:{'b' * 12}:grants -->",
            "<!-- drift:dev:incomplete: -->",
            "<!-- drift:dev:missing: -->",
        ]
    )
    bodies = " ".join(i["body"] for i in github.issues.values())
    assert "The scan stopped before it saved a report." in bodies
    assert "ran at 2026-12-21T03:00:00+00:00" in bodies
    # The next late scan does not open a second issue about it while the first is open.
    scanned(github, monkeypatch, capsys, result="clean", missed="2026-12-22T03:00:00+00:00")
    assert sum("missing" in i["body"] for i in github.issues.values()) == 1
