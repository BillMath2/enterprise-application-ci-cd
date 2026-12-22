import json
import shutil
from pathlib import Path

import pytest

from entra_iac import guardrails, repository
from entra_iac.repository import DIRECTORY_ROLES, GRAPH_PERMISSIONS, TEMPLATES

ROOT = Path(__file__).parents[1]


class Sandbox:
    """A copy of the real manifests that a test can break."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def edit(self, path: str, change) -> None:
        file = self.root / path
        data = json.loads(file.read_text(encoding="utf-8"))
        change(data)
        file.write_text(json.dumps(data), encoding="utf-8")

    def add(self, path: str, data: dict) -> None:
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(json.dumps(data), encoding="utf-8")

    def problems(self) -> list[str]:
        repo, problems = repository.load(self.root)
        return [str(p) for p in problems + guardrails.check(repo)]


@pytest.fixture
def root() -> Path:
    return ROOT


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    for folder in ("environments", "applications", "policies", "schemas", "checks", "agents"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    for path in (TEMPLATES, GRAPH_PERMISSIONS, DIRECTORY_ROLES):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / path, tmp_path / path)
    return Sandbox(tmp_path)
