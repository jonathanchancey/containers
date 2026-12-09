import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

source = Path(__file__).resolve().parent
revision = "a" * 40
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "bin").mkdir()
    (root / "albedo").mkdir()
    shutil.copyfile(source / "release-notes.py", root / "albedo/release-notes.py")
    (root / ".github/workflows").mkdir(parents=True)
    (root / ".github/workflows/albedo.yaml").write_text("fixture")
    (root / "albedo/flake.lock").write_text(
        json.dumps(
            {
                "nodes": {
                    "root": {"inputs": {"albedo": "albedo"}},
                    "albedo": {"locked": {"rev": revision}},
                }
            }
        )
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for key, value in {
        "user.name": "fixture",
        "user.email": "fixture@example.invalid",
        "uploadpack.allowFilter": "true",
    }.items():
        subprocess.run(["git", "config", key, value], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "commit",
            "-qm",
            "fixture",
        ],
        cwd=root,
        check=True,
    )

    def commit_id():
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip()

    baseline = commit_id()

    def commit(subject, body=None, path="albedo/fixture"):
        (root / path).write_text(subject)
        subprocess.run(["git", "add", path], cwd=root, check=True)
        subprocess.run(
            ["git", "commit", "-qm", subject, *(["-m", body] if body else [])],
            cwd=root,
            check=True,
        )
        return commit_id()

    (root / "bin/gh").write_text("""#!/usr/bin/env bash
set -euo pipefail
case "$1 $2" in
  'release list') [[ "${API_FAIL:-false}" != true ]]; printf '%s' "${PREVIOUS_TAG:-}" ;;
  'release download') cp "$PREVIOUS_JSON" "$RUNNER_TEMP/previous-release.json" ;;
  'release create') printf '%s\\n' "$@" > "$RUNNER_TEMP/created" ;;
  *) exit 90 ;;
esac
""")
    (root / "bin/nix").write_text("""#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == flake ]]; then exit 0; fi
if [[ "$*" == *login* ]]; then cat >/dev/null; touch "$RUNNER_TEMP/registry-auth.json"; exit 0; fi
[[ "${COPY_FAIL:-false}" != true ]]
printf 'sha256:fixture' > "$RUNNER_TEMP/image-digest"
""")
    for path in (root / "bin").iterdir():
        path.chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(root / "bin") + ":" + os.environ["PATH"],
        "GITHUB_REPOSITORY": "fixture/containers",
        "GITHUB_SHA": baseline,
        "GITHUB_RUN_NUMBER": "93",
        "GITHUB_RUN_ATTEMPT": "2",
        "UPSTREAM_REVISION": revision,
        "RUNNER_TEMP": str(root),
        "GITHUB_OUTPUT": str(root / "output"),
        "REGISTRY_USER": "fixture",
        "REGISTRY_PASSWORD": "fixture",
    }

    def prepare(**changes):
        (root / "output").unlink(missing_ok=True)
        return subprocess.run(
            ["bash", str(source / "prepare-release.sh")],
            cwd=root,
            env={**env, **changes},
            check=False,
            capture_output=True,
            text=True,
        )

    def check_publish(result, expected):
        assert result.returncode == 0, result.stderr
        assert (
            root / "output"
        ).read_text().strip() == f"publish={str(expected).lower()}"

    notes_file = root / "release-notes.md"
    check_publish(prepare(), True)
    assert "no previous release metadata" in notes_file.read_text()
    metadata = json.loads((root / "release.json").read_text())
    assert (
        metadata["tag"].endswith(".93.2") and metadata["upstream_revision"] == revision
    )
    (root / "baseline.json").write_text(json.dumps(metadata))
    previous = {
        "PREVIOUS_TAG": "albedo-20261029.92.1",
        "PREVIOUS_JSON": str(root / "baseline.json"),
    }
    check_publish(prepare(**previous), False)
    check_publish(prepare(**previous, FORCE_RELEASE="true"), True)
    assert (
        "rebuilt from the same upstream and packaging revisions"
        in notes_file.read_text()
    )

    missing_asset = {**previous, "PREVIOUS_JSON": str(root / "missing.json")}
    assert prepare(**missing_asset).returncode != 0
    check_publish(prepare(**missing_asset, FORCE_RELEASE="true"), True)
    assert "no previous release metadata" in notes_file.read_text()

    commit("feat(cli): add a switch")
    commit("fix: repair startup")
    commit("perf: trim startup work")
    commit("deps(nix): refresh dependencies")
    commit("fix!: change the output format")
    footer_revision = commit(
        "ci: update the image contract", "BREAKING CHANGE: move the data directory"
    )
    commit("test: add fixture coverage")
    legacy_revision = commit("restore the session list")
    packaging_revision = commit("fix: unrelated repository change", path="unrelated")
    check_publish(prepare(**previous, GITHUB_SHA=packaging_revision), True)
    notes = notes_file.read_text()
    for section in (
        "breaking changes",
        "features",
        "fixes",
        "performance",
        "dependencies and maintenance",
        "other changes",
    ):
        assert f"**{section}**" in notes, notes
    assert notes.index("**breaking changes**") < notes.index("**features**")
    assert "move the data directory" in notes and footer_revision in notes
    assert "change the output format" in notes
    assert "restore the session list" in notes and legacy_revision in notes
    assert (
        "unrelated repository change" not in notes
        and "add fixture coverage" not in notes
    )
    assert "#### albedo changes" not in notes
    assert "/release.json" in notes and "/flake.lock" in notes
    assert "back up the persistent home" in notes

    upstream_metadata = root / "upstream.json"
    upstream_metadata.write_text(
        json.dumps({**metadata, "upstream_revision": legacy_revision})
    )
    upstream_baseline = root / "upstream-baseline.json"
    upstream_baseline.write_text(
        json.dumps({**metadata, "upstream_revision": baseline})
    )

    def render(current, previous, checkout=root):
        return subprocess.check_output(
            [
                "python3",
                str(source / "release-notes.py"),
                root.as_uri(),
                env["GITHUB_REPOSITORY"],
                current,
                previous,
            ],
            cwd=checkout,
            text=True,
        )

    upstream_notes = render(upstream_metadata, upstream_baseline)
    assert (
        "#### albedo changes" in upstream_notes
        and "#### container packaging" not in upstream_notes
    )
    assert (
        "add a switch" in upstream_notes
        and f"{root.as_uri()}/commit/{legacy_revision}" in upstream_notes
    )
    rollback_notes = render(upstream_baseline, upstream_metadata)
    assert (
        "revision switched from" in rollback_notes
        and "add a switch" not in rollback_notes
    )

    shallow = root / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", root.as_uri(), shallow],
        cwd=root,
        check=True,
    )
    assert (shallow / ".git/shallow").is_file()
    assert render(root / "release.json", root / "baseline.json", shallow) == notes
    assert not (shallow / ".git/shallow").exists()

    assert prepare(UPSTREAM_REVISION="main; false").returncode != 0
    assert prepare(API_FAIL="true").returncode != 0
    result = subprocess.run(
        ["bash", str(source / "publish-release.sh")],
        cwd=root,
        env={**env, "GITHUB_SHA": packaging_revision},
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    published = json.loads((root / "release.json").read_text())
    assert published["digest"] == "sha256:fixture"
    args = (root / "created").read_text().splitlines()
    assert (
        "--prerelease" in args
        and "albedo/flake.lock" in args
        and str(root / "release.json") in args
    )
    assert args[args.index("--target") + 1] == packaging_revision
    assert args[args.index("--notes-file") + 1] == str(notes_file)
    assert notes_file.read_text() == notes
    assert not (root / "registry-auth.json").exists()
    (root / "created").unlink()
    result = subprocess.run(
        ["bash", str(source / "publish-release.sh")],
        cwd=root,
        env={**env, "COPY_FAIL": "true"},
        check=False,
        capture_output=True,
    )
    assert result.returncode != 0 and not (root / "created").exists()
    assert not (root / "registry-auth.json").exists()
print(
    "passed: release decisions, grouped upstream and packaging changelogs, rollback notes, release assets and digest, copy failure, credential cleanup"
)
