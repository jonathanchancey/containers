import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

GROUPS = {
    "breaking changes": set(),
    "features": {"feat"},
    "fixes": {"fix", "revert"},
    "performance": {"perf"},
    "dependencies and maintenance": {"build", "chore", "deps", "refactor"},
    "other changes": set(),
}
INTERNAL_TYPES = {"ci", "docs", "lint", "style", "test"}
CONVENTIONAL = re.compile(r"^([a-z][\w-]*)(?:\(([^)]+)\))?(!)?: (.+)$", re.IGNORECASE)
BREAKING = re.compile(
    r"^BREAKING[ -]CHANGE: (.+(?:\n(?![\w-]+(?:: | #)|\s*$).+)*)", re.MULTILINE
)
PACKAGING_PATHS = ("albedo", ".github/workflows/albedo.yaml")


def git(directory, *args):
    return subprocess.check_output(["git", "-C", directory, *args], text=True)


def markdown(text):
    return re.sub(r"([\\`*_~\[\]<>])", r"\\\1", text)


def changes(title, directory, url, previous, current, *paths):
    if previous == current:
        return

    print(f"#### {title}\n")
    ancestry = subprocess.run(
        ["git", "-C", directory, "merge-base", "--is-ancestor", previous, current],
        check=False,
    )
    if ancestry.returncode == 1:
        print(
            f"revision switched from [`{previous[:9]}`]({url}/commit/{previous}) "
            f"to [`{current[:9]}`]({url}/commit/{current}).\n"
        )
        return
    ancestry.check_returncode()

    grouped = {name: [] for name in GROUPS}
    log = git(
        directory,
        "log",
        "--full-history",
        "--no-merges",
        "-z",
        "--format=%H%x00%s%x00%b",
        f"{previous}..{current}",
        "--",
        *paths,
    )
    if log:
        fields = iter(log.removesuffix("\0").split("\0"))
        for revision, subject, body in zip(fields, fields, fields, strict=True):
            match = CONVENTIONAL.fullmatch(subject)
            kind, scope, bang, description = (
                match.groups() if match else ("", "", "", subject)
            )
            kind = kind.lower()
            breaking = BREAKING.search(body)
            if bang or breaking:
                group = "breaking changes"
            elif kind in INTERNAL_TYPES:
                continue
            else:
                group = next(
                    (name for name, types in GROUPS.items() if kind in types),
                    "other changes",
                )
            summary = f"**{markdown(scope)}** · " if scope else ""
            summary += markdown(description)
            if breaking:
                detail = " ".join(breaking[1].split())
                if detail != description:
                    summary += f" · {markdown(detail)}"
            link = f"[`{revision[:9]}`]({url}/commit/{revision})"
            grouped[group].append(f"- {summary} ({link})")

    if not any(grouped.values()):
        print("no changelog entries for this revision range.\n")
    for group, entries in grouped.items():
        if entries:
            print(f"**{group}**\n")
            print("\n".join(entries) + "\n")


def main(upstream, repository, metadata_path, previous_path=None):
    current = json.loads(Path(metadata_path).read_text())
    packaging_url = f"https://github.com/{repository}"
    if previous_path:
        previous = json.loads(Path(previous_path).read_text())
        old, new = previous["upstream_revision"], current["upstream_revision"]
        if old != new:
            with TemporaryDirectory() as history:
                git(history, "init", "--bare", "--quiet")
                git(
                    history,
                    "fetch",
                    "--quiet",
                    "--no-tags",
                    "--filter=tree:0",
                    upstream,
                    old,
                    new,
                )
                changes("albedo changes", history, upstream, old, new)
        old_packaging = previous["packaging_revision"]
        packaging = current["packaging_revision"]
        if old_packaging != packaging:
            if git(".", "rev-parse", "--is-shallow-repository").strip() == "true":
                git(".", "fetch", "--unshallow", "--no-tags", "origin", packaging)
            changes(
                "container packaging",
                ".",
                packaging_url,
                old_packaging,
                packaging,
                *PACKAGING_PATHS,
            )
        elif old == new:
            print("rebuilt from the same upstream and packaging revisions.\n")
    else:
        print("no previous release metadata for a changelog.\n")

    tag = current["tag"]
    assets = f"{packaging_url}/releases/download/albedo-{tag}"
    print("back up the persistent home before upgrading.\n")
    print(
        f"image digest and build inputs are in [`release.json`]({assets}/release.json) "
        f"and [`flake.lock`]({assets}/flake.lock)."
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
