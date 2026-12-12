"""The private publish process sends only approved public files. Uses a local Git remote."""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "contracts/fixtures/demo.json"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("pr", ROOT / "scripts/publish_release.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = load()


def git(directory: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(directory), *arguments], check=True, capture_output=True, encoding="utf-8"
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    for path in (remote, work):
        path.mkdir()
    git(remote, "init", "--quiet", "--bare", "-b", "main")
    git(work, "init", "--quiet", "-b", "main")
    git(work, "config", "user.name", "Test")
    git(work, "config", "user.email", "test@example.invalid")
    (work / ".gitignore").write_text(".local/\n", "utf-8")
    old = work / "apps/web/public/data/v1/reports/old.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}", "utf-8")
    git(work, "add", ".")
    git(work, "commit", "--quiet", "-m", "base")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "--quiet", "origin", "main")
    return work


def test_push_sends_only_the_approved_release(repository: Path) -> None:
    approval = release.prepare(repository, FIXTURE)
    (repository / "private.txt").write_text("secret", "utf-8")
    git(repository, "add", "private.txt")
    git(repository, "commit", "--quiet", "-m", "unpushed private work")

    branch = release.push(repository, approval, open_pull_request=False)

    remote = repository.parent / "remote.git"
    changed = git(remote, "diff", "--name-only", "--no-renames", "main", branch).splitlines()
    assert all(path.startswith("apps/web/public/data/v1/") for path in changed)
    assert "apps/web/public/data/v1/reports/old.json" in changed  # Replaced, not merged.
    assert approval in git(remote, "log", "-1", "--format=%B", branch)
    assert git(repository, "branch", "--show-current") == "main"
    assert git(repository, "branch", "--list", "publish/*") == ""
    assert git(repository, "status", "--porcelain") == ""


def test_an_empty_release_is_not_staged(repository: Path, tmp_path: Path) -> None:
    empty = tmp_path / "empty.json"
    empty.write_text("[]", "utf-8")
    with pytest.raises(SystemExit, match="would blank the site"):
        release.prepare(repository, empty)
    assert not (repository / ".local/publish/v1").exists()


def test_changed_or_unapproved_releases_are_never_pushed(repository: Path) -> None:
    approval = release.prepare(repository, FIXTURE)
    staged = repository / ".local/publish/v1"
    with pytest.raises(SystemExit, match="not the one you approved"):
        release.push(repository, "0" * 64, open_pull_request=False)

    extra = staged / "notes.txt"
    extra.write_text("private", "utf-8")
    with pytest.raises(SystemExit, match="Unexpected staged files"):
        release.push(repository, approval, open_pull_request=False)
    extra.unlink()

    report = next((staged / "reports").iterdir())
    report.write_bytes(report.read_bytes() + b" ")
    with pytest.raises(SystemExit, match="does not match the manifest"):
        release.push(repository, approval, open_pull_request=False)

    assert git(repository.parent / "remote.git", "branch", "--list", "publish/*") == ""
