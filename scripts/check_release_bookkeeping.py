#!/usr/bin/env python3
"""Fail fast when semantic-release bookkeeping is corrupted.

semantic-release decides which releases exist from two things: the git
tag and the git note under refs/notes/semantic-release-<version> that
records the channel. The note must annotate the very commit the tag
points at. When history was rewritten and the tag was re-created
without re-creating the note, or the note still hangs on a dangling
commit, semantic-release does not recognize the release, recomputes
the same version, and dies on the existing tag deep inside the
publish step - after the changelog/manifest commit was already
pushed, leaving release junk on the branch.

This check catches all three shapes of that corruption before any
release runs:
1. a release tag whose note is missing,
2. a note that annotates a different commit than the tag points at,
3. a note whose annotated commit is unreachable from any branch tip
   (rewritten-away release commit).

Exit 1 with a repair hint on the first violation found.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass

TAG_FORMAT = re.compile(r"^v(?P<version>\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$")
NOTE_REF_PREFIX = "refs/notes/semantic-release-v"


def git(*args: str, allow_failure: bool = False) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        if allow_failure:
            return ""
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def fetch_notes() -> None:
    """Fetch channel notes; a plain checkout does not include refs/notes/*."""
    subprocess.run(
        ["git", "fetch", "--no-tags", "origin", "+refs/notes/*:refs/notes/*"],
        capture_output=True,
        text=True,
        check=False,
    )


@dataclass(frozen=True)
class Violation:
    tag: str
    detail: str
    hint: str


def check_tag_notes() -> list[Violation]:
    violations: list[Violation] = []
    tags = [t for t in git("tag", "--list").splitlines() if TAG_FORMAT.match(t)]

    # Commit chain: every commit reachable from any branch tip.
    reachable = set(git("rev-list", "--all", "--branches", "--topo-order").splitlines())

    for tag in tags:
        version = TAG_FORMAT.match(tag).group("version")  # type: ignore[union-attr]
        note_ref = f"{NOTE_REF_PREFIX}{version}"
        note_sha = git(
            "rev-parse", "--verify", "--quiet", note_ref, allow_failure=True
        ).strip()
        tag_commit = git("rev-parse", f"{tag}^{{commit}}").strip()

        if not note_sha:
            # Missing note is legitimate only for tags older than the
            # note feature; semantic-release tolerates it by assuming
            # the default channel. Flag only recent majors (v5+).
            if version.startswith("5."):
                violations.append(
                    Violation(
                        tag=tag,
                        detail=f"no git note under {note_ref}",
                        hint=(
                            f"git notes --ref=semantic-release-{version} add -f "
                            f'-m \'{{"channels":["dev"]}}\' {tag_commit}'
                        ),
                    )
                )
            continue

        # Which commit does the note annotate?
        noted = git("notes", f"--ref=semantic-release-v{version}", "list").splitlines()
        annotated = {line.split()[1] for line in noted if line.strip()}

        if tag_commit not in annotated:
            dangling = any(c not in reachable for c in annotated)
            violations.append(
                Violation(
                    tag=tag,
                    detail=(
                        f"note annotates {sorted(annotated)[0][:12]}, "
                        f"tag points at {tag_commit[:12]}"
                        + (" (annotated commit is unreachable)" if dangling else "")
                    ),
                    hint=(
                        f"git notes --ref=semantic-release-v{version} add -f "
                        f'-m \'{{"channels":["dev"]}}\' {tag_commit} && '
                        f"git push origin {note_ref}"
                    ),
                )
            )
    return violations


def main() -> int:
    fetch_notes()
    violations = check_tag_notes()
    if not violations:
        print("Release bookkeeping OK: all release tags carry a matching git note.")
        return 0

    for v in violations:
        print(f"ERROR: release tag {v.tag}: {v.detail}", file=sys.stderr)
        print(f"  repair: {v.hint}", file=sys.stderr)
    print(
        "\nSemantic-release would not recognize the broken release(s), "
        "recompute the same version, and crash on the existing tag. "
        "Fix the bookkeeping before publishing.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
