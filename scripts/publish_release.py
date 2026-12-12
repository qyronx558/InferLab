"""Private publish process: stage locally, review, then push only approved public files.

`prepare` writes a validated release to the Git-ignored .local/publish and prints an
approval hash. `push` refuses anything that differs from that hash, then opens a pull
request containing only apps/web/public/data/v1. Every connection is outbound.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from inferlab_api import publish

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = "apps/web/public/data/v1"


def git(directory: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(directory), *arguments], capture_output=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise SystemExit(f"git {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def verified_release(staged: Path) -> tuple[publish.Manifest, str]:
    """Return the manifest and approval hash only if every staged byte is accounted for."""
    raw = (staged / "manifest.json").read_bytes()
    manifest = publish.Manifest.model_validate_json(raw)
    expected = {"manifest.json"}
    for entry in (*manifest.reports, manifest.models, manifest.methodology):
        name = entry.path.removeprefix("/data/v1/")
        expected.add(name)
        path = staged / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry.sha256:
            raise SystemExit(f"Staged file does not match the manifest: {name}")
    actual = {path.relative_to(staged).as_posix() for path in staged.rglob("*") if path.is_file()}
    if actual != expected:
        raise SystemExit(f"Unexpected staged files: {sorted(actual - expected)}")
    # The manifest holds every asset checksum, so this one hash binds the whole release.
    return manifest, hashlib.sha256(raw).hexdigest()


def prepare(root: Path, fixture: Path | None) -> str:
    output = root / ".local" / "publish"
    arguments = ["--output", str(output)]
    if fixture is not None:
        arguments += ["--fixture", str(fixture)]
    if publish.main(arguments) != 0:
        raise SystemExit(1)
    manifest, approval = verified_release(output / "v1")
    if not manifest.reports:
        shutil.rmtree(output / "v1")
        raise SystemExit("No published reports found. An empty release would blank the site.")
    print(f"\nRelease {manifest.release_id} ({manifest.label}) is staged in {output / 'v1'}")
    for report in manifest.reports:
        print(f"  {report.id}  {report.label}  {report.title}")
    print("\nRead every file above: the repository is public and a push cannot be recalled.")
    print(f"Then run: uv run python scripts/publish_release.py push --approve {approval}")
    return approval


def push(root: Path, approval: str, *, open_pull_request: bool = True) -> str:
    staged = root / ".local" / "publish" / "v1"
    if not (staged / "manifest.json").is_file():
        raise SystemExit("Nothing is staged. Run prepare first.")
    manifest, actual = verified_release(staged)
    if actual != approval:
        raise SystemExit("The staged release is not the one you approved. Review it again.")

    branch = f"publish/{manifest.release_id}"
    git(root, "fetch", "origin", "main")
    with tempfile.TemporaryDirectory(prefix="inferlab-publish-") as name:
        # A separate worktree of origin/main: local edits and commits cannot leak in.
        checkout = Path(name) / "checkout"
        git(root, "worktree", "add", "--quiet", "-b", branch, str(checkout), "origin/main")
        try:
            target = checkout / PUBLIC
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(staged, target)
            git(checkout, "add", "--all", "--", PUBLIC)
            changed = git(checkout, "diff", "--cached", "--name-only").splitlines()
            if not changed or any(not path.startswith(PUBLIC + "/") for path in changed):
                raise SystemExit(f"Refusing to publish unexpected changes: {changed}")
            title = f"data: publish {manifest.release_id} ({manifest.label})"
            git(checkout, "commit", "--quiet", "-m", title, "-m", f"Approved manifest: {approval}")
            git(checkout, "push", "--quiet", "origin", branch)
        finally:
            git(root, "worktree", "remove", "--force", str(checkout))
            git(root, "branch", "-D", branch)
    print(f"Pushed {branch} with {len(changed)} changed files.")
    if open_pull_request:
        body = f"Reviewed static release.\n\nApproved manifest SHA-256: `{approval}`"
        command = ["gh", "pr", "create", "--base", "main", "--head", branch]
        result = subprocess.run([*command, "--title", title, "--body", body], cwd=root)
        if result.returncode != 0:
            print("The branch is pushed; open its pull request on GitHub.", file=sys.stderr)
    return branch


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("prepare", help="stage and verify a release; sends nothing")
    stage.add_argument("--fixture", type=Path, help="reviewed report JSON instead of the database")
    send = commands.add_parser("push", help="push the approved release and open a pull request")
    send.add_argument("--approve", required=True, metavar="SHA256")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(ROOT, args.fixture)
    else:
        push(ROOT, args.approve)


if __name__ == "__main__":
    main()
